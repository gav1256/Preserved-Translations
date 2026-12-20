"""Read the design of one scanned page: what is text (and how it is set),
and what is decoration (ornaments, frames, rules, boxes, pictures).

The OCR layout gives the text lines. Everything else on the page that is
ink but not a text line is artwork: it is cut out of the scan, cleaned,
and placed again where it was. Lines the OCR read badly (an ornament band
read as letters, dot leaders in an index) are artwork too, so nothing on
the page is lost, and a page rebuilt in its own language looks like the
printed one. The result is a page model (plain JSON) that pdf.py and
docx.py set on fresh pages."""
from __future__ import annotations

import re

import cv2
import numpy as np

LETTER = re.compile(r"[א-תA-Za-z0-9]")
HEB_NUM = re.compile(r"^[\s\-–—.()\[\]]*([0-9]{1,4}|[א-ת]{1,3}['\"׳״]?[א-ת]?)[\s\-–—.()\[\]]*$")


# roles the OCR layout (schema 2) decides itself: taken as they are
OCR_ROLES = ("pageno", "footnote", "title", "caption")
_NUM_PUNCT = re.compile(r"[\s\-–—.,:'\"׳״()\[\]]")


def page_number(text: str) -> str | None:
    """The page number a short text reads as: digits, or a Hebrew numeral
    written properly (יז, קכג; not רש"י or any short word), else None."""
    t = _NUM_PUNCT.sub("", text or "")
    if re.fullmatch(r"[0-9]{1,4}", t):
        return t
    if not re.fullmatch(r"[א-ת]{1,4}", t):
        return None
    try:
        from sefer_ocr import marks
    except Exception:  # pragma: no cover - engine missing: the old loose test
        return t if HEB_NUM.match(text or "") else None
    return t if marks.value(t) is not None else None


def _ink(gray: np.ndarray) -> np.ndarray:
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    b = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 51, 15)
    n, lab, st, _ = cv2.connectedComponentsWithStats(b, 8)
    keep = np.zeros(n, np.uint8)
    keep[1:] = st[1:, cv2.CC_STAT_AREA] >= 6
    return keep[lab].astype(bool)


def _paper(rgb: np.ndarray) -> np.ndarray:
    """The page itself (not the table, a thumb or the next page's edge)."""
    try:
        from sefer_ocr.preprocess import paper_mask
        m = paper_mask(rgb)
    except Exception:  # pragma: no cover - engine missing: whole image
        return np.ones(rgb.shape[:2], bool)
    # the paper's own bounding box: the dark edge of a photo is not artwork
    ys, xs = np.nonzero(m)
    if not len(ys):
        return np.ones(rgb.shape[:2], bool)
    out = np.zeros(m.shape, bool)
    out[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
    return out & m


def paper_color(rgb: np.ndarray, ink: np.ndarray) -> np.ndarray:
    bg = rgb[~ink]
    if bg.size == 0:
        return np.array([255, 255, 255])
    return np.percentile(bg.reshape(-1, 3), 75, axis=0)


def stroke(ink: np.ndarray, box) -> float:
    """Stroke width of the ink in a box: twice the median distance to the
    paper along the strokes' middle lines (bold type has thicker strokes)."""
    x0, y0, x1, y1 = (max(0, int(v)) for v in box)
    crop = ink[y0:y1, x0:x1].astype(np.uint8)
    if crop.sum() < 20:
        return 0.0
    dt = cv2.distanceTransform(crop, cv2.DIST_L2, 3)
    ridge = (dt >= 1) & (dt >= cv2.dilate(dt, np.ones((3, 3), np.uint8)) - 1e-6)
    return 2.0 * float(np.median(dt[ridge])) if ridge.any() else 0.0


def _textlike(line: dict, body: float, ink: np.ndarray, role: str, lone_number: bool = False) -> bool:
    """Is this OCR line real text (and not an ornament, a rule or dots read
    as letters)? lone_number: the OCR named no page number on this page,
    so a numeral alone in the head or foot row is taken for it even when
    it read with little confidence (the ב of a daf)."""
    t = line.get("text") or ""
    x0, y0, x1, y1 = line["bbox"]
    w = max(1, x1 - x0)
    letters = len(LETTER.findall(t))
    if not letters:
        return False
    if role in ("pageno", "head", "foot") and page_number(t) and w < 6 * body:
        # a page number
        if role == "pageno" or line.get("conf", 0) > 50:
            return True
        if lone_number and w < 3 * body and 0.6 * body <= y1 - y0 <= 3 * body:
            return True
    if line.get("conf", 0) < 45:
        return False
    if letters * body / w < 0.42:  # far too few letters for its width
        return False
    if line.get("conf", 0) >= 80:
        return True
    # an ornament band: most of its ink in pieces much larger than letters
    crop = ink[max(0, y0):y1, max(0, x0):x1].astype(np.uint8)
    if crop.size:
        n, lab, st, _ = cv2.connectedComponentsWithStats(crop, 8)
        big = st[1:, cv2.CC_STAT_WIDTH] > 3.2 * body
        area = st[1:, cv2.CC_STAT_AREA]
        if area.sum() and area[big].sum() > 0.45 * area.sum():
            return False
    return True


def _components(mask: np.ndarray, gap: int) -> list[list[int]]:
    """Boxes of the pieces of mask, joining pieces less than gap apart."""
    if not mask.any():
        return []
    k = max(1, gap)
    grown = cv2.dilate(mask.astype(np.uint8), np.ones((k, k), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(grown, 8)
    out = []
    for i in range(1, n):
        x, y, w, h, a = st[i]
        sub = mask[y:y + h, x:x + w] & (lab[y:y + h, x:x + w] == i)
        ys, xs = np.nonzero(sub)
        if len(ys):
            out.append([int(x + xs.min()), int(y + ys.min()), int(x + xs.max() + 1), int(y + ys.max() + 1)])
    return out


def _inside(a, b, slack=0) -> bool:
    return a[0] >= b[0] - slack and a[1] >= b[1] - slack and a[2] <= b[2] + slack and a[3] <= b[3] + slack


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def _ink_color(rgb: np.ndarray, mask: np.ndarray, r) -> list:
    x0, y0, x1, y1 = r
    px = rgb[y0:y1, x0:x1][mask[y0:y1, x0:x1]]
    if not len(px):
        return [30, 30, 30]
    return [int(v) for v in np.median(px, axis=0)]


def _letter_row(m: np.ndarray, body: float):
    """The box of the widest row of letter-sized pieces inside a region
    (a title in a frame), or None."""
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
    if n < 5:
        return None
    x, y, w, h = st[1:, 0], st[1:, 1], st[1:, 2], st[1:, 3]
    let = (h > 0.6 * body) & (h < 3.2 * body) & (w < 3 * body) & (w > 0.15 * body)
    if let.sum() < 4:
        return None
    cy = y + h / 2
    best = None
    for c in np.unique(np.round(cy[let] / body)):
        sel = let & (np.abs(cy / body - c) <= 1.0)
        if sel.sum() >= 4:
            box = [int(x[sel].min()), int(y[sel].min()), int((x + w)[sel].max()), int((y + h)[sel].max())]
            if box[2] - box[0] >= 3 * body and (best is None or sel.sum() > best[0]):
                best = (sel.sum(), box)
    return best[1] if best else None


def _join_text_rows(regions: list, art: np.ndarray, body: float) -> list:
    """Words of a line the OCR missed come out as separate pieces: join
    letter-like pieces on one row, less than two letters apart."""
    rows = [r for r in regions if _looks_like_text(art[r[1]:r[3], r[0]:r[2]], body, loose=True)]
    rest = [r for r in regions if r not in rows]
    rows.sort(key=lambda r: r[0])
    out: list = []
    for r in rows:
        for o in out:
            v = min(o[3], r[3]) - max(o[1], r[1])
            ho, hr = o[3] - o[1], r[3] - r[1]
            # (a running head in two sizes is two heads, even close together)
            if v > 0.5 * min(ho, hr) and r[0] - o[2] < 1.2 * body and max(ho, hr) <= 1.35 * min(ho, hr):
                o[:] = [min(o[0], r[0]), min(o[1], r[1]), max(o[2], r[2]), max(o[3], r[3])]
                break
        else:
            out.append(list(r))
    return rest + out


def _looks_like_text(m: np.ndarray, body: float, loose: bool = False) -> bool:
    """A row of letter-sized pieces (a running head or a title the OCR
    missed), not one long ornament."""
    h, w = m.shape
    if not (0.7 * body <= h <= 3.5 * body and w >= 1.5 * body):
        return False
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
    if n < (2 if loose else 4):
        return False
    hs, ws, areas = st[1:, 3], st[1:, 2], st[1:, 4]
    # (touching letters make wider pieces: a loose look allows a word's worth)
    letterish = (hs > 0.5 * body) & (hs < 2.6 * body) & (ws < (4.0 if loose else 2.5) * body)
    return areas[letterish].sum() > 0.7 * areas.sum() and letterish.sum() >= (1 if loose else 3)


_TESS: dict = {}


def reocr(rgb: np.ndarray, box, body: float, psm: str = "7") -> dict | None:
    """Read a region the OCR skipped (one line) with tesseract's Hebrew
    model; a text item when it reads well, else None."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    from PIL import Image

    if not shutil.which("tesseract"):
        return None
    if "dir" not in _TESS:
        try:
            from sefer_ocr import models
            d = models.ensure("heb_rivok")
            _TESS["dir"] = str(models.combined([d, models.system_tessdata()])) if d else None
            _TESS["lang"] = "heb_rivok" if d else "heb"
        except Exception:
            _TESS["dir"], _TESS["lang"] = None, "heb"
    x0, y0, x1, y1 = box
    pad = int(0.5 * body)
    H, W = rgb.shape[:2]
    crop = rgb[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "r.png"
        Image.fromarray(crop).save(p)
        cmd = ["tesseract", str(p), "-", "-l", _TESS["lang"], "--psm", psm,
               "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"]
        if _TESS["dir"]:
            cmd[3:3] = ["--tessdata-dir", _TESS["dir"]]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, encoding="utf-8").stdout
        except (OSError, subprocess.SubprocessError):
            return None
    words, confs = [], []
    for row in out.splitlines()[1:]:
        f = row.split("\t")
        if len(f) >= 12 and f[11].strip() and f[10] not in ("-1",):
            words.append(f[11].strip())
            confs.append(float(f[10]))
    text = " ".join(words)
    letters = len(LETTER.findall(text))
    if not words or np.mean(confs) < 70 or letters * body / max(1, x1 - x0) < 0.35:
        return None
    hgt = y1 - y0
    return {"type": "text", "id": f"r{x0}_{y0}", "seg": None, "role": "", "bbox": [x0, y0, x1, y1],
            "lines": [{"bbox": [x0, y0, x1, y1], "text": text, "body": min(hgt * 0.72, 3 * body),
                       "height": hgt, "ocr": "reread"}],
            "text": text, "stream": None, "para": None, "kind": "text", "reread": True}


def _surrounds(art: np.ndarray, r, t, body: float) -> bool:
    """Does the artwork of region r lie round text box t (above and below
    it, or on both sides), as a frame or a shaded bar does?"""
    x0, y0, x1, y1 = t
    m = int(0.2 * body)
    above = art[r[1]:max(r[1], y0 - m), x0:x1].any()
    below = art[min(r[3], y1 + m):r[3], x0:x1].any()
    left = art[y0:y1, r[0]:max(r[0], x0 - m)].any()
    right = art[y0:y1, min(r[2], x1 + m):r[2]].any()
    behind = art[y0:y1, x0:x1].mean() > 0.3 if y1 > y0 and x1 > x0 else False
    return bool((above and below) or (left and right) or behind)


def _hollow_box(ink: np.ndarray, b, body: float) -> float | None:
    """If the ink of region b is a rectangle outline, its line width."""
    x0, y0, x1, y1 = b
    w, h = x1 - x0, y1 - y0
    if w < 4 * body or h < 2 * body:
        return None
    crop = ink[y0:y1, x0:x1]
    t = max(2, int(0.25 * body))
    edges = [crop[:t].mean(1).max(), crop[-t:].mean(1).max(), crop[:, :t].mean(0).max(), crop[:, -t:].mean(0).max()]
    if min(edges) < 0.6:
        return None
    rows = crop.mean(1)
    thick = max(1, int((rows > 0.5).sum() / 2)) if (rows > 0.5).sum() < 6 * t else t
    return float(thick)


F_HEB = re.compile(r"[\u05d0-\u05ea]")
F_LAT = re.compile(r"[A-Za-z]")


def analyse(rgb: np.ndarray, layout: dict) -> dict:
    """The page model of one scanned image (see the module notes)."""
    H, W = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    ink = _ink(gray) & _paper(rgb)
    body = float(layout.get("body_size") or 20.0)
    segs = [s for s in layout.get("segments", []) if s.get("kind") != "skip"]
    gutter = layout.get("gutter")
    halves = [(0, W)]
    if gutter:
        halves = [(0, int(gutter)), (int(gutter), W)]

    # ---- text lines: real ones become text, the rest artwork
    schema = int(layout.get("schema") or 1)
    levels = {st.get("id"): st.get("level") for st in layout.get("streams") or []}
    scripts = {st.get("id"): st.get("script") for st in layout.get("streams") or []}
    lone_number = schema >= 2 and not any(s.get("role") == "pageno" for s in segs)
    items, text_boxes = [], []
    for s in segs:
        role = s.get("role") or ""
        good = [l for l in s["lines"] if _textlike(l, body, ink, role, lone_number)]
        if not good:
            continue
        bb = [min(l["bbox"][0] for l in good), min(l["bbox"][1] for l in good),
              max(l["bbox"][2] for l in good), max(l["bbox"][3] for l in good)]
        items.append({"type": "text", "id": s["id"], "seg": s["id"], "role": role, "bbox": bb,
                      "lines": [{"bbox": l["bbox"], "text": l["text"], "body": l.get("body") or body,
                                 "height": l["height"], "ocr": l.get("ocr", "")} for l in good],
                      "text": s.get("text", ""), "stream": s.get("stream"), "para": s.get("para"),
                      "kind": s.get("kind"), "found_by": s.get("found_by"),
                      "ocr_role": role, "level": levels.get(s.get("stream")),
                      "stream_script": scripts.get(s.get("stream"))})
        for l in good:
            text_boxes.append(l["bbox"])

    # a word or two in the other script, alone, on a page of one script is
    # letters in a picture (the OCR reads a photo's background), not text
    minority = None
    heb = sum(len(F_HEB.findall(it["text"])) for it in items)
    lat = sum(len(F_LAT.findall(it["text"])) for it in items)
    if max(heb, lat) >= 200 and min(heb, lat) * 10 < max(heb, lat):
        minority = F_HEB if heb < lat else F_LAT
        keep = []
        for it in items:
            t = it["text"]
            if len(it["lines"]) == 1 and len(t.split()) <= 2 and \
                    len(minority.findall(t)) > len((F_LAT if minority is F_HEB else F_HEB).findall(t)):
                continue
            keep.append(it)
        items = keep
        text_boxes = [l["bbox"] for it in items for l in it["lines"]]

    # ---- artwork: ink that no text line explains
    art = ink.copy()
    pad = max(2, int(0.18 * body))
    for x0, y0, x1, y1 in text_boxes:
        art[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad] = False
    # specks
    n, lab, st, _ = cv2.connectedComponentsWithStats(art.astype(np.uint8), 8)
    small = np.zeros(n, bool)
    small[1:] = (st[1:, cv2.CC_STAT_AREA] < max(12, 0.08 * body * body)) & \
                (st[1:, cv2.CC_STAT_WIDTH] < body) & (st[1:, cv2.CC_STAT_HEIGHT] < body)
    art[small[lab]] = False
    # the dark edge of the photo along its border (page edge, the next
    # page, a shadow) is not artwork
    edge = 0.025 * min(W, H)
    xs, ys, ws, hs = st[:, 0], st[:, 1], st[:, 2], st[:, 3]
    border = (xs <= 2) | (ys <= 2) | (xs + ws >= W - 2) | (ys + hs >= H - 2)
    thin = (np.minimum(ws, hs) < edge) | ((ws < 0.06 * W) & (hs > 0.3 * H)) | ((hs < 0.04 * H) & (ws > 0.5 * W) & ((ys <= 2) | (ys + hs >= H - 2)))
    # ...nor a strip of shadow just inside it
    mx, my = 0.035 * W, 0.02 * H
    in_strip = (xs + ws <= mx) | (xs >= W - mx) | (ys + hs <= my) | (ys >= H - my)
    drop = np.zeros(n, bool)
    drop[1:] = ((border & thin) | in_strip)[1:]
    art[drop[lab]] = False
    # shaded areas (a grey bar behind a heading) are artwork even without ink
    paper = paper_color(rgb, ink)
    # (the paper's brightness with the letters closed over: dark type alone,
    # however bold, leaves no shade)
    k = int(1.6 * body) | 1
    back = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    back = cv2.blur(back, (k, k)).astype(int)
    shade = (back < float(np.mean(paper)) - 28) & (back > 60) & _paper(rgb)
    shade = cv2.morphologyEx(shade.astype(np.uint8), cv2.MORPH_OPEN,
                             np.ones((int(body), int(body)), np.uint8)).astype(bool)
    # a shadow at the edge of the photo is not a shaded box
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(shade.astype(np.uint8), 8)
    for i in range(1, n2):
        x, y, w, h = st2[i, :4]
        if x < 0.06 * W or y < 0.04 * H or x + w > 0.94 * W or y + h > 0.96 * H:
            shade[lab2 == i] = False
    regions = _components(art | shade, int(0.6 * body))
    regions = _join_text_rows(regions, art, body)
    text_items = [it for it in items]
    for r in regions:
        x0, y0, x1, y1 = r
        w, h = x1 - x0, y1 - y0
        if w * h < 0.6 * body * body:
            continue
        # the dark edge of the photo along its border is not artwork
        edge = 0.025 * min(W, H)
        if (x0 <= 2 or y0 <= 2 or x1 >= W - 2 or y1 >= H - 2) and min(w, h) < edge:
            continue
        inner = [it for it in text_items if it["role"] not in ("head", "foot")
                 and _inside(it["bbox"], r, slack=int(0.3 * body))
                 and _surrounds(art | shade, r, it["bbox"], body)]
        if inner:
            # a frame is round its text, not a page-wide band that happens to
            # have a line of text between two of its pieces
            tb = [min(i["bbox"][0] for i in inner), min(i["bbox"][1] for i in inner),
                  max(i["bbox"][2] for i in inner), max(i["bbox"][3] for i in inner)]
            if w * h > 10 * max(1, (tb[2] - tb[0]) * (tb[3] - tb[1])):
                inner = []
            # nor a whole page of text in a picture's surround: a frame holds
            # a title of a line or few
            elif sum(len(i["lines"]) for i in inner) > 4 or w * h > 0.35 * W * H / len(halves):
                inner = []
        crop_ink = art[y0:y1, x0:x1]
        fill = float(crop_ink.mean()) if crop_ink.size else 0.0
        if h <= max(3, 0.45 * body) and w >= 3 * body:
            items.append({"type": "rule", "bbox": r, "thick": float(max(1, h)), "color": _ink_color(rgb, art, r)})
            continue
        if w <= max(3, 0.45 * body) and h >= 3 * body:
            items.append({"type": "rule", "bbox": r, "thick": float(max(1, w)), "vertical": True,
                          "color": _ink_color(rgb, art, r)})
            continue
        if inner:
            t = _hollow_box(art, r, body)
            sh = shade[y0:y1, x0:x1].mean() if shade[y0:y1, x0:x1].size else 0
            if t and sh < 0.3:
                items.append({"type": "box", "bbox": r, "thick": t})
            else:
                items.append({"type": "art", "kind": "frame", "bbox": r,
                              "holes": [it["bbox"] for it in inner]})
            for it in inner:
                it["in_frame"] = True
                it["frame_box"] = list(r)
            continue
        kind = "ornament"
        if h >= 2.2 * body and w >= 6 * body:
            # a frame with a title the OCR missed inside it
            row = _letter_row(art[y0:y1, x0:x1], body)
            if row:
                tb = [x0 + row[0], y0 + row[1], x0 + row[2], y0 + row[3]]
                read = reocr(rgb, tb, body)
                if read:
                    read["in_frame"] = True
                    read["frame_box"] = list(r)
                    items.append(read)
                    items.append({"type": "art", "kind": "frame", "bbox": r, "holes": [tb]})
                    continue
        if _looks_like_text(art[y0:y1, x0:x1], body):
            read = reocr(rgb, r, body)
            if read:
                items.append(read)
                continue
        dark = gray[y0:y1, x0:x1]
        if w * h > 0.04 * W * H and (dark < 110).mean() > 0.25 and fill > 0.25:
            kind = "picture"
        items.append({"type": "art", "kind": kind, "bbox": r})

    # a frame that holds text lines needs the text taken out of the artwork
    for it in items:
        if it.get("type") == "art" and it.get("kind") == "frame":
            it["holes"] = [l["bbox"] for t in items if t["type"] == "text" and t.get("in_frame")
                           and _inside(t["bbox"], it["bbox"], int(0.3 * body)) for l in t["lines"]]

    # pieces that lie inside a frame's title (read twice) or inside another
    # text item go
    frames = [it for it in items if it.get("kind") == "frame"]
    texts_now = [it for it in items if it["type"] == "text"]

    def covered(it):
        if it["type"] == "text" and not it.get("reread"):
            return False  # text from the layout always stays
        b = it["bbox"]
        area = max(1, (b[2] - b[0]) * (b[3] - b[1]))
        own = it["bbox"] if it.get("kind") == "frame" else it.get("frame_box")
        for f in frames:
            if f["bbox"] == own:
                continue
            if any(_overlap(b, h) > 0.6 * area for h in f.get("holes", [])) and \
                    (f["bbox"][2] - f["bbox"][0]) * (f["bbox"][3] - f["bbox"][1]) > area:
                return True
        if it["type"] == "text" and it.get("reread") and not it.get("in_frame"):
            return any(o is not it and _overlap(b, o["bbox"]) > 0.6 * area for o in texts_now)
        return False
    items = [it for it in items if not covered(it)]
    if minority is not None:
        other = F_LAT if minority is F_HEB else F_HEB
        items = [it for it in items if not (it.get("reread") and len(it["text"].split()) <= 2
                                            and len(minority.findall(it["text"])) > len(other.findall(it["text"])))]
    _text_style(items, ink, body, W, H, halves, schema)
    page = {"image": layout.get("image"), "size": [W, H], "body_px": body, "halves": halves, "schema": schema,
            "paper": [int(v) for v in paper], "direction": layout.get("direction", "rtl"), "items": items}
    return page


# ------------------------------------------------------------ text styles
def _columns(texts: list[dict], body: float) -> list[tuple[int, int]]:
    """Column extents: the edges of multi-line paragraphs, clustered."""
    spans = sorted((it["bbox"][0], it["bbox"][2]) for it in texts if len(it["lines"]) >= 2
                   and it["role"] not in ("head", "foot", "pageno"))
    cols: list[list[tuple[int, int]]] = []
    for a, b in spans:
        for c in cols:
            ca = np.median([x for x, _ in c])
            cb = np.median([y for _, y in c])
            if min(b, cb) - max(a, ca) > 0.6 * min(b - a, cb - ca):
                c.append((a, b))
                break
        else:
            cols.append([(a, b)])
    out = []
    for c in cols:
        out.append((int(np.percentile([x for x, _ in c], 20)), int(np.percentile([y for _, y in c], 80))))
    return sorted(out)


def _main_size(texts: list[dict], body: float, half: int | None = None) -> float:
    """The type size of the page's main text: the OCR's main stream
    (level 0) when the layout has streams, line for line; else the
    paragraphs of three lines or more (on a page of commentary those are
    the commentary, which is why the stream is asked first)."""
    ts = [t for t in texts if t["role"] not in ("head", "foot", "pageno") and (half is None or t.get("half") == half)]
    main = [t["size_px"] for t in ts if t.get("level") == 0 and not t.get("reread") for _ in t["lines"]]
    if not main:
        main = [t["size_px"] for t in ts if len(t["lines"]) >= 3]
    return float(np.median(main)) if main else body


def _text_style(items: list[dict], ink: np.ndarray, body: float, W: int, H: int, halves, schema: int = 1) -> None:
    texts = [it for it in items if it["type"] == "text"]
    if not texts:
        return
    cols = _columns(texts, body)
    for it in texts:
        ls = it["lines"]
        it["size_px"] = float(np.median([l["body"] for l in ls]))
        it["stroke"] = float(np.median([stroke(ink, l["bbox"]) for l in ls])) / max(1.0, it["size_px"])
        rtl = sum(1 for ch in it["text"] if "֐" <= ch <= "׿") >= \
            sum(1 for ch in it["text"] if ch.isascii() and ch.isalpha())
        it["dir"] = "rtl" if rtl else "ltr"
        # the column it sits in
        cx = (it["bbox"][0] + it["bbox"][2]) / 2
        col = [c for c in cols if c[0] - body <= cx <= c[1] + body]
        half = [h for h in halves if h[0] <= cx < h[1]] or [halves[0]]
        if col:
            c = min(col, key=lambda c: c[1] - c[0])
        else:
            c = (it["bbox"][0], it["bbox"][2])
        if len(ls) >= 2 and it["bbox"][2] - it["bbox"][0] < 0.6 * (c[1] - c[0]):
            # a narrower column of its own (footnotes in two columns under
            # full-width text)
            c = (it["bbox"][0], it["bbox"][2])
        it["column"] = [int(min(c[0], it["bbox"][0])), int(max(c[1], it["bbox"][2]))]
        it["half"] = halves.index(half[0])
        x0c, x1c = it["column"]
        bottoms = [l["bbox"][3] for l in ls]
        diffs = sorted(b - a for a, b in zip(bottoms, bottoms[1:]) if b > a)
        it["pitch_px"] = float(diffs[len(diffs) // 2]) if diffs else 1.6 * it["size_px"]
        # alignment and indents (offsets from the column edge where lines start)
        start = (lambda l: x1c - l["bbox"][2]) if rtl else (lambda l: l["bbox"][0] - x0c)
        end = (lambda l: l["bbox"][0] - x0c) if rtl else (lambda l: x1c - l["bbox"][2])
        tol = 0.8 * body
        if len(ls) == 1:
            l = ls[0]
            a, b = start(l), end(l)
            if a > 1.2 * body and b > 1.2 * body and abs(a - b) < max(2.5 * body, 0.25 * (a + b)):
                it["align"] = "center"
            else:
                it["align"] = "start"
        else:
            full = [end(l) < tol for l in ls[:-1]]
            centred = all(start(l) > tol and abs(start(l) - end(l)) < 2 * body for l in ls)
            it["align"] = "center" if centred else ("justify" if sum(full) >= 0.6 * len(full) else "start")
        offs = [max(0.0, start(l)) for l in ls]
        it["indent"] = {"first": offs[0], "second": offs[1] if len(offs) > 1 else 0.0,
                        "rest": float(np.median(offs[2:])) if len(offs) > 2 else (offs[1] if len(offs) > 1 else 0.0)}
        # bold lead words: the first words of the first line, darker than the rest
        it["lead_bold"] = _lead_bold(ink, ls[0], rtl)
    # strokes are compared within each half (a spread's two pages are often
    # lit and inked differently)
    bases = {}
    for h in range(len(halves)):
        ts = [it for it in texts if it["half"] == h] or texts
        strokes = [it["stroke"] for it in ts if it["role"] not in ("head", "foot", "pageno") and len(it["lines"]) >= 2]
        bases[h] = float(np.median(strokes)) if strokes else float(np.median([it["stroke"] for it in ts]))
    mains = {h: _main_size(texts, body, h) for h in range(len(halves))}
    drop = []
    body_top = min((t["bbox"][1] for t in texts if not t.get("reread") and len(t["lines"]) >= 2), default=0)
    for it in texts:
        base = bases[it["half"]]
        thin = it["stroke"] < 0.6 * base
        # a faint shape in a picture, read as letters (a running head above
        # the text, or a title in its frame, is kept: their sizes are rough)
        if thin and it.get("reread") and not it.get("in_frame") and \
                (it["bbox"][3] > body_top or len(it["text"].strip()) <= 1):
            drop.append(it)
            continue
        if it.get("reread") or it.get("in_frame") or it.get("found_by"):
            continue
        if it["stroke"] < 0.75 * base and len(it["lines"]) == 1 and it["size_px"] > 1.3 * mains[it["half"]]:
            # a line box that took in two lines (or a line and a caption):
            # thin strokes for its height, so its size is the text's own
            it["size_px"] = mains[it["half"]]
            it["merged"] = True
    for it in drop:
        texts.remove(it)
        items.remove(it)
    for it in texts:
        base = bases[it["half"]]
        it["bold"] = bool(it["stroke"] > 1.25 * base)
        it["weight"] = 900 if it["stroke"] > 1.75 * base else (700 if it["bold"] else 400)
        it["role"] = _role(it, texts, items, body, H, schema)
    _prose_lines(texts, body)
    _scripts(texts, body)
    # the OCR named no page number and several pieces of the head row read
    # as numerals (the ב of "סימן ב"): the page number is the outermost one
    for h, (a, b) in enumerate(halves):
        nums = [it for it in texts if it["half"] == h and it["role"] == "pageno" and it.get("ocr_role") != "pageno"
                and not it.get("in_frame")]
        if len(nums) > 1:
            mid = (a + b) / 2
            keep = max(nums, key=lambda it: abs((it["bbox"][0] + it["bbox"][2]) / 2 - mid))
            for it in nums:
                if it is not keep and it.get("ocr_role") == "head":
                    it["role"] = "head"


# the end of a sentence: Hebrew sof pasuq (":" or "׃"), a full stop, ? or !,
# maybe inside brackets, quote marks or an editor's {braces}
SENTENCE_END = re.compile(r"[.:׃?!][\s\]\)\}\"'״׳]*$")


def ends_sentence(text: str) -> bool:
    return bool(SENTENCE_END.search((text or "").strip()))


def _prose_lines(texts: list[dict], body: float) -> None:
    """Lines of running text the OCR took for headings, made text again.

    Old books (and many seforim) centre the last line of a section, and open
    a paragraph with a large first word (the name of the sign, the chapter
    word "ואם"). The OCR then calls the centred closing line, or the opening
    line with its big word, a heading, and the edition breaks a sentence in
    two around a heading ("... and his eyes" / "ARE LARGE, AND HE IS
    STUBBORN." / "And if it is a female ..." / "of form. Her forehead ...").

    A "heading" is taken back into its paragraph only when the page shows
    it to be prose, both of these:
      * it touches a paragraph of the same column at normal line spacing
        (less than 0.8 of a letter between them; a heading stands apart);
      * the sentence runs through: closing line, the paragraph above it
        has no sentence end, and its last line is full or the closing line
        ends the sentence (old books taper a paragraph's last lines
        towards the centre, so its last line is short); opening line, the
        "heading" itself has no sentence end and its last line is full.
    It then takes the paragraph's stream, para and level, so translation
    and the flowing edition set it as part of that paragraph. A closing
    line the OCR called a foot (the last line of the page, in the page's
    furniture), or made a paragraph of its own, is taken back the same
    way."""
    def tol(it):
        return 2.0 * max(body, it.get("size_px") or body)

    def full_last(it, ref):    # the item's last line runs to the end of the column of `ref`
        line = max(it["lines"], key=lambda l: l["bbox"][3])
        x0c, x1c = ref["column"]
        g = (line["bbox"][0] - x0c) if ref.get("dir") == "rtl" else (x1c - line["bbox"][2])
        return g < tol(ref)

    def same_column(a, b):
        ov = min(a["column"][1], b["column"][1]) - max(a["column"][0], b["column"][0])
        return ov > 0.6 * min(a["column"][1] - a["column"][0], b["column"][1] - b["column"][0])

    def runs(it):
        return it["role"] in ("body", "small") and (it.get("level") or 0) == 0 \
            and not it.get("reread") and not it.get("in_frame")
    prose = [it for it in texts if runs(it)]
    for it in texts:
        loose_foot = it["role"] in ("body", "foot") and it.get("ocr_role") == "foot" and (it.get("level") or 0) < 0
        # a centred closing line the OCR made a paragraph of its own
        lone_end = it["role"] == "body" and it.get("align") == "center" and len(it["lines"]) <= 2 \
            and (it.get("level") or 0) == 0
        if (it["role"] not in ("heading", "title") and not loose_foot and not lone_end) \
                or it.get("in_frame") or it.get("reread") \
                or len(it["lines"]) > 4 or it.get("ocr_role") == "title":
            continue
        top, bot = it["bbox"][1], it["bbox"][3]
        above = [p for p in prose if p["half"] == it["half"] and same_column(p, it)
                 and -0.8 * body < top - p["bbox"][3] < 0.8 * body]
        below = [p for p in prose if p["half"] == it["half"] and same_column(p, it)
                 and -0.8 * body < p["bbox"][1] - bot < 0.8 * body]
        # (a closing line that ends its sentence may be a box that took in a little more)
        size_ok = bool(above) and it["size_px"] <= (1.45 if ends_sentence(it["text"]) else 1.15) * \
            max(p["size_px"] for p in above)
        to = None
        if above and size_ok:
            p = max(above, key=lambda p: p["bbox"][3])
            # (the closing line may run on into the next section's first word: "...: קשת")
            if not ends_sentence(p["text"]) and (full_last(p, p) or ends_sentence(it["text"])
                                                 or bool(re.search(r"[:׃]\s+\S{1,8}$", it["text"].strip()))):
                to = p
        if to is None and below and not loose_foot and not lone_end:
            p = min(below, key=lambda p: p["bbox"][1])
            # an opening line: full measure, the sentence runs on into the paragraph
            if not ends_sentence(it["text"]) and full_last(it, p) and \
                    (it["bbox"][2] - it["bbox"][0]) > 0.85 * (p["column"][1] - p["column"][0]):
                to = p
                if it["size_px"] > 1.3 * p["size_px"]:
                    # a box that took in two or three lines of the paragraph
                    it["size_px"] = p["size_px"]
                    it["merged"] = True
        if to is None:
            continue
        if lone_end and to.get("para") == it.get("para"):
            continue
        it["was_role"] = it["role"]
        it["role"] = "body"
        it["prose"] = True
        for k in ("stream", "para", "level", "column"):
            it[k] = to.get(k)


def _scripts(texts: list[dict], body: float) -> None:
    """it["script"]: "rashi" for text printed in Rashi script, else "square".

    A line's `ocr` tag names the reader that won (DictaRashi), not the type
    on the page: on a Talmud page that reader wins for the Gemara and the
    running head too. So the tag is only a hint, weighed with where the
    text stands: the layout's own word when a stream carries `script`;
    else Rashi script only for commentary (a stream below the main one, a
    footnote, smaller type) read by the Rashi reader, and never for a
    running head, page number, heading or title. Main text read by the
    Rashi reader is Rashi script only on a page with no such commentary
    (a book printed wholly in Rashi script)."""
    plain = ("body", "small", "footnote", "caption", "")
    # a stream is read as one: the reader that won most of its lines
    votes: dict = {}
    for it in texts:
        if it["role"] in plain:
            v = votes.setdefault(it.get("stream") or id(it), [0, 0])
            v[0] += sum("rashi" in (l.get("ocr") or "").lower() for l in it["lines"])
            v[1] += len(it["lines"])

    def tagged(it):
        v = votes.get(it.get("stream") or id(it))
        return bool(v) and 2 * v[0] > v[1]
    main = _main_size(texts, body)
    comm = [it for it in texts if tagged(it) and it["role"] in plain and it["size_px"] <= 1.05 * main
            and ((it.get("level") or 0) >= 1 or it["role"] in ("footnote", "small"))]
    ids = {id(it) for it in comm}
    for it in texts:
        given = it.get("stream_script")
        if given in ("rashi", "square"):
            it["script"] = given if it["role"] in plain or given == "square" else "square"
        elif id(it) in ids or (tagged(it) and it["role"] in plain and not comm):
            it["script"] = "rashi"
        else:
            it["script"] = "square"


def _lead_bold(ink: np.ndarray, line: dict, rtl: bool) -> int:
    words = (line.get("text") or "").split()
    if len(words) < 3:
        return 0
    try:
        from ..learn import split_line
        boxes = split_line(ink.astype(np.uint8), line["bbox"], words, rtl)
    except Exception:
        return 0
    ws = [stroke(ink, b) for b in boxes]
    rest = float(np.median(ws[2:])) if len(ws) > 2 else 0.0
    if rest <= 0:
        return 0
    n = 0
    for w in ws[:3]:
        if w > 1.25 * rest:
            n += 1
        else:
            break
    return n


def _role(it: dict, texts: list[dict], items: list[dict], body: float, H: int, schema: int = 1) -> str:
    """body, heading, title, head (running head), pageno, footnote, caption.
    A role the OCR layout gives (schema 2) is taken as it is; the guesses
    below are for layouts without one and for text the OCR left plain."""
    role = it["role"]
    txt = " ".join(l["text"] for l in it["lines"]).strip()
    if schema >= 2 and role == "pageno":
        return role   # also one in a cartouche
    if it.get("in_frame"):
        return "title"
    if schema >= 2 and role in OCR_ROLES:
        return role
    named = schema >= 2 and any(t.get("ocr_role") == "pageno" for t in texts if t.get("half") == it.get("half"))
    if it.get("reread") and not role:
        # a line read again from the artwork: where on the page is it?
        y0, y1 = it["bbox"][1], it["bbox"][3]
        body_top = min((t["bbox"][1] for t in texts if not t.get("reread") and t["role"] not in ("head", "foot", "pageno")),
                       default=0.1 * H)
        body_bot = max((t["bbox"][3] for t in texts if not t.get("reread") and t["role"] not in ("head", "foot", "pageno")),
                       default=0.9 * H)
        if y1 <= body_top:
            role = "foot" if y0 > 0.5 * H else "head"
        elif y0 >= body_bot:
            role = "foot"
    if role == "foot" and page_number(txt) and not named:
        return "pageno"
    if role == "head":
        if page_number(txt) and not named:
            return "pageno"
        return "head"
    size = it["size_px"]
    main_size = _main_size(texts, body)
    if it.get("in_frame"):
        return "title"
    # under a rule or an ornament in the lower part of the page, smaller: a footnote
    y0 = it["bbox"][1]
    if size < 0.9 * main_size and y0 > 0.55 * H:
        above = [a for a in items if a["type"] in ("rule", "art") and a["bbox"][3] <= y0 + body
                 and a["bbox"][1] > 0.45 * H and a["bbox"][2] - a["bbox"][0] > 3 * body]
        if above:
            return "footnote"
    if len(it["lines"]) <= 2 and (role == "heading" or it["align"] == "center" or size > 1.12 * main_size) \
            and (it.get("bold") or size > 1.08 * main_size or role == "heading"):
        return "title" if size > 1.5 * main_size else "heading"
    if size < 0.85 * main_size:
        return "small"
    return "body"
