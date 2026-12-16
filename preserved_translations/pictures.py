"""Page pictures found again in a folder of photos, by the pages' own text lines.

A book whose layouts are here without their page pictures (a backup made
without pictures, a book moved without its photos) can be shown, checked
and read again once its pictures are back. The photos in a folder are
matched to the pages by the text lines each page's layout has: a photo is
the page's when ink stands in the photo where the layout has its lines, and
not just above, below or beside them (a neighbouring page of the same book
has lines in the same places, but not the same short lines and headings).

* A photo of the very size of the page is tried as it is first (one of a
  size no other photo has, when most of its ink lies on the page's lines),
  and one of that size turned on its side, turned either way.
* Else the photo is fitted: its rows and columns of ink against the
  layout's lines give the scale and shift (each side on its own: a photo
  cropped or flattened another way), and the fit is checked line by line.
  A photo of the very size of another page near it is not fitted: it is
  that page's.
* Photos are tried near the place in the folder where the page is expected
  (the folder is taken in name order; the expected place follows the
  pages already found, also those of an earlier search).
* Last, a page still without its picture (a title page with no line read,
  a contents page whose dot leaders spoil the fit, a page of ornaments)
  takes the one photo near its place that has its very size (or turned),
  when it is unused and no other page left near it has that size: the
  size of a photo flattened by the app that took it is as good as a name
  (photos of one camera, all of one size, are not taken so). Only when
  nearly all pages found were found as they are (SIZE_TELLS): the folder
  holds the very photos the layouts were made from. A page
  with lines takes it only when some of the photo's ink lies on them
  (LONE_EXPLAINED). Noted with "how": "by size".

A page's picture is the photo cut and scaled to the layout's frame, so the
layout's boxes stand on it (work/pages/<image>). What was found is noted in
work/pages_found.json. Pages that have a picture are left alone.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

D = 2                 # photos are compared at half size
MIN_FIT = 0.05        # a photo is the page's when its lines fit at least this well ...
MARGIN = 0.05         # ... and this much better than the next photo tried
WINDOW = 12           # photos tried on each side of the place where the page is expected
SAME_EXPLAINED = 0.6  # a photo of a size of its own: taken as it is when this share of its ink lies on the page's lines
MAX_STRETCH = 0.1     # a photo fitted with one side scaled more than this share beyond the other is not the page
REFINE = 3            # photos fitted line by line (the best by rows and columns of ink)
LONE_EXPLAINED = 0.3  # the last look (by size): a page with lines takes the photo when this share of its ink is on them ...
SIZE_TELLS = 0.9      # ... only when this share of the pages found (SIZE_MIN or more) were found as they are, by size:
SIZE_MIN = 10         # the folder holds the very photos the layouts were made from
EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}


NEAR_MIN = 5          # a folder beside a backup is offered for the search when it holds this many photos
NEAR_DIRS = 60        # folders looked into beside a backup, at most


def _natural(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def photos_in(folder: Path) -> list[Path]:
    """The photos of a folder in name order (page 2 before page 10)."""
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in EXTS),
                  key=lambda p: _natural(p.name))


def photos_near(place: Path, skip: Path | None = None) -> tuple[Path, int] | None:
    """A folder of photos beside a file (a backup without pictures): PLACE
    itself or a folder in it (not SKIP, the library), the one with most
    photos, NEAR_MIN or more. Returns (folder, number of photos) or None."""
    place = Path(place)
    best = None
    try:
        dirs = [place] + sorted(d for d in place.iterdir() if d.is_dir() and not d.name.startswith((".", "_")))
    except OSError:
        return None
    for d in dirs[:NEAR_DIRS + 1]:
        if skip is not None and Path(d).resolve() == Path(skip).resolve():
            continue
        try:
            n = sum(1 for p in d.iterdir() if p.is_file() and p.suffix.lower() in EXTS)
        except OSError:
            continue
        if n >= NEAR_MIN and (best is None or n > best[1]):
            best = (d, n)
    return best


def _ink(gray):
    """Dark strokes (1) on the paper (0), whatever the light across the photo."""
    import cv2
    return cv2.adaptiveThreshold(gray, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)


def text_lines(lay: dict) -> list[list[float]]:
    """The layout's lines of text, as boxes."""
    out = []
    for sg in lay.get("segments") or []:
        for ln in sg.get("lines") or []:
            if (ln.get("text") or "").strip() and len(ln.get("bbox") or []) == 4:
                out.append(list(ln["bbox"]))
    return out


def line_fit(ink, lines: list, tf=(1.0, 1.0, 0.0, 0.0), q: float = 20) -> float:
    """How well the boxes LINES (layout pixels, at half size), placed by TF
    (sx, sy, tx, ty: photo = s * layout + t), stand on lines of ink in INK:
    per line, the ink inside against the ink just above or below it (the
    lesser) and just beside its ends (the greater), from -1 to 1; the
    places that other lines cover are left out of those bands (lines set
    close, a second column). The Q-th percentile of the lines: one page's
    photo fits nearly every line; a neighbouring page's misses its short
    lines and headings."""
    import numpy as np
    H, W = ink.shape
    sx, sy, tx, ty = tf
    boxes = [(int(x0 * sx + tx), int(y0 * sy + ty), int(x1 * sx + tx), int(y1 * sy + ty)) for x0, y0, x1, y1 in lines]
    free = np.ones((H, W), bool)
    for X0, Y0, X1, Y1 in boxes:
        free[max(0, Y0):max(0, Y1), max(0, X0):max(0, X1)] = False

    def band(y0, y1, x0, x1):
        y0, y1, x0, x1 = max(0, y0), min(H, y1), max(0, x0), min(W, x1)
        if y1 <= y0 or x1 <= x0:
            return 0.0
        f = free[y0:y1, x0:x1]
        n = int(f.sum())
        return float(ink[y0:y1, x0:x1][f].sum()) / n if n >= 4 else 0.0
    sc = []
    for X0, Y0, X1, Y1 in boxes:
        h = max(2, Y1 - Y0)
        if X0 < 0 or Y0 < 0 or X1 > W or Y1 > H or X1 - X0 < 4 or Y1 - Y0 < 1:
            sc.append(-1.0)
            continue
        inside = float(ink[Y0:Y1, X0:X1].mean())
        above, below = band(Y0 - h // 2, Y0, X0, X1), band(Y1, Y1 + h // 2, X0, X1)
        left, right = band(Y0, Y1, X0 - 2 * h, X0 - h // 4), band(Y0, Y1, X1 + h // 4, X1 + 2 * h)
        out = max(min(above, below), left, right)
        sc.append((inside - out) / (inside + out + 1e-6))
    return float(np.percentile(sc, q)) if sc else -1.0


class Photo:
    """A photo at half size: its ink, and its rows and columns of ink (made once)."""

    def __init__(self, path: Path, turn: int = 0):
        import cv2
        import numpy as np
        from PIL import Image
        self.path, self.turn = Path(path), turn
        with Image.open(self.path) as im:
            g = im.convert("L")
            if turn:
                g = g.rotate(turn, expand=True)      # degrees, counter-clockwise
            self.size = g.size
            g = np.array(g)
        g = cv2.resize(g, (max(1, g.shape[1] // D), max(1, g.shape[0] // D)), interpolation=cv2.INTER_AREA)
        self.ink = _ink(g)
        blob = cv2.morphologyEx(self.ink, cv2.MORPH_CLOSE, np.ones((1, 9), np.uint8))
        self.rows = blob.sum(1).astype(np.float32)
        self.cols = blob.sum(0).astype(np.float32)
        self.csum = np.concatenate([np.zeros((self.ink.shape[0], 1), np.int32),
                                    np.cumsum(self.ink, 1, dtype=np.int32)], 1)    # ink of any stretch of a row


def explained(ph: "Photo", lines: list, tf) -> float:
    """The share of the photo's ink, across the stretch the page's lines
    span and down the page's frame, that lies on the rows of those lines
    (LINES at half size, placed by TF). A page fitted a few lines off
    leaves lines of ink unexplained."""
    import numpy as np
    H, W = ph.ink.shape
    sx, sy, tx, ty = tf
    if not lines:
        return 0.0
    X0 = int(max(0, min(b[0] for b in lines) * sx + tx))
    X1 = int(min(W, max(b[2] for b in lines) * sx + tx))
    Y0 = int(max(0, min(b[1] for b in lines) * sy + ty - 4))
    Y1 = int(min(H, max(b[3] for b in lines) * sy + ty + 4))
    if X1 - X0 < 4 or Y1 - Y0 < 4:
        return 0.0
    rows = (ph.csum[Y0:Y1, X1] - ph.csum[Y0:Y1, X0]).astype(np.float64)
    on = np.zeros(Y1 - Y0, bool)
    for x0, y0, x1, y1 in lines:
        a, b = int(y0 * sy + ty) - Y0 - 2, int(y1 * sy + ty) - Y0 + 2
        on[max(0, a):max(0, b)] = True
    total = rows.sum()
    return float(rows[on].sum() / total) if total > 0 else 0.0


def score(ph: "Photo", lines: list, tf) -> float:
    """line_fit, less half the share of the ink left unexplained (explained)."""
    return line_fit(ph.ink, lines, tf) - 0.5 * (1 - explained(ph, lines, tf))


def _profiles(lay: dict, lines: list):
    import numpy as np
    W, H = lay.get("size") or [0, 0]
    r, c = np.zeros(int(H) // D + 1, np.float32), np.zeros(int(W) // D + 1, np.float32)
    for x0, y0, x1, y1 in lines:
        r[int(y0) // D:int(y1) // D] += (x1 - x0) / D
        c[int(x0) // D:int(x1) // D] += (y1 - y0) / D
    return r, c


def _best_1d(lp, pp, scales) -> tuple[float, float, int]:
    """The scale and shift that lay the layout's profile LP best on the
    photo's PP: (correlation, scale, shift)."""
    import cv2
    import numpy as np
    pz = (pp - pp.mean()) / (pp.std() + 1e-6)
    out = (-9.0, 1.0, 0)
    for s in scales:
        n = max(8, int(len(lp) * s))
        t = cv2.resize(lp.reshape(1, -1), (n, 1), interpolation=cv2.INTER_AREA).ravel()
        t = (t - t.mean()) / (t.std() + 1e-6)
        cc = np.correlate(np.concatenate([np.zeros(n, np.float32), pz, np.zeros(n, np.float32)]), t, "valid") / n
        i = int(cc.argmax())
        if cc[i] > out[0]:
            out = (float(cc[i]), float(s), i - n)
    return out


def rough(lay: dict, lines: list, ph: Photo) -> tuple[float, tuple]:
    """Scale and shift of each side by rows and columns of ink, coarse then
    fine (LINES in full-size pixels): (score, (sx, sy, tx, ty), the shifts at half size)."""
    import numpy as np
    lr, lc = _profiles(lay, lines)
    ry = _best_1d(lr, ph.rows, np.arange(0.7, 1.301, 0.02))
    ry = _best_1d(lr, ph.rows, np.arange(ry[1] - 0.02, ry[1] + 0.021, 0.005))
    rx = _best_1d(lc, ph.cols, np.arange(0.7, 1.301, 0.02))
    rx = _best_1d(lc, ph.cols, np.arange(rx[1] - 0.02, rx[1] + 0.021, 0.005))
    return ry[0] + rx[0], (rx[1], ry[1], rx[2], ry[2])


def fit(lay: dict, ph: Photo, lines: list | None = None, as_is: bool = True) -> tuple[float, tuple]:
    """How well photo PH is the page of layout LAY, and where: (fit,
    (sx, sy, tx, ty) in full-size pixels: photo = s * layout + t). A photo
    of the page's very size is tried as it is first."""
    lines = text_lines(lay) if lines is None else lines
    half = [[v / D for v in b] for b in lines]
    if as_is and list(ph.size) == list(lay.get("size") or []):
        f = score(ph, half, (1.0, 1.0, 0.0, 0.0))
        if f >= MIN_FIT:
            return f, (1.0, 1.0, 0.0, 0.0)
    _, tf = rough(lay, lines, ph)
    best = (score(ph, half, tf), tf)
    for _ in range(2):              # each side in turn, about the place the ink's rows and columns gave
        sx, sy, tx, ty = best[1]
        for tf in [(sx + a, sy, tx + b, ty) for a in (-0.02, -0.01, -0.005, 0, 0.005, 0.01, 0.02)
                   for b in (-12, -8, -4, 0, 4, 8, 12)] + \
                  [(sx, sy + a, tx, ty + b) for a in (-0.01, -0.005, 0, 0.005, 0.01) for b in (-6, -4, -2, 0, 2, 4, 6)]:
            f = score(ph, half, tf)
            if f > best[0]:
                best = (f, tf)
    f, (sx, sy, tx, ty) = best
    if abs(sx / sy - 1) > MAX_STRETCH:
        f = -1.0                    # one side scaled far more than the other: lines that fit by chance
    return f, (sx, sy, tx * D, ty * D)


def found_path(work: Path) -> Path:
    return Path(work) / "pages_found.json"


def missing(book) -> list[str]:
    """The pages whose layout has no picture (work/pages/<image>)."""
    out = []
    for lp in sorted((book.work / "layout").glob("*.json")):
        try:
            lay = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (book.work / "pages" / lay.get("image", lp.stem + ".png")).exists():
            out.append(lp.stem)
    return out


def put_picture(book, key: str, photo: Path, tf: tuple, turn: int = 0) -> Path:
    """The photo (turned TURN degrees counter-clockwise: one taken
    sideways) cut and scaled to the frame of page KEY's layout, saved as
    its picture."""
    import cv2
    import numpy as np
    from PIL import Image
    lay = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
    W, H = (int(v) for v in lay["size"])
    out = book.work / "pages" / lay.get("image", key + ".png")
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(photo) as im:
        im = im.convert("RGB") if im.mode not in ("RGB", "L") else im.copy()
    if turn:
        im = im.rotate(turn, expand=True)
    if tuple(tf) == (1.0, 1.0, 0.0, 0.0) and im.size == (W, H):
        pic = im
    else:
        sx, sy, tx, ty = tf
        a = np.array(im)
        m = np.array([[sx, 0, tx], [0, sy, ty]], np.float32)
        a = cv2.warpAffine(a, m, (W, H), flags=cv2.INTER_AREA | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        pic = Image.fromarray(a)
    pic.save(out, compress_level=1) if out.suffix.lower() == ".png" else pic.save(out)
    return out


def find_in_folder(book, folder, progress=None, keys: list[str] | None = None, as_is: bool = True) -> dict:
    """Find the pictures of the pages that have none (KEYS: these pages)
    among the photos of FOLDER and put them in place, page by page with
    progress (Stop keeps what was found). Returns {"found": n, "pages":
    pages looked for, "photos": photos in the folder, "by_size": found as
    they are, "not_found": [page keys]}. AS_IS False: every photo is
    fitted, also one of the page's very size (to measure the fitting)."""
    photos = photos_in(Path(folder))
    want = missing(book) if keys is None else list(keys)
    order = [lp.stem for lp in sorted((book.work / "layout").glob("*.json"))]
    pos = {k: i for i, k in enumerate(order)}
    fp = found_path(book.work)
    try:
        found = json.loads(fp.read_text(encoding="utf-8"))
        found = found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        found = {}
    used = {v.get("photo") for v in found.values() if isinstance(v, dict)}
    ratio = len(photos) / max(1, len(order))
    from collections import Counter
    from PIL import Image
    sizes = []
    for p in photos:
        try:
            with Image.open(p) as im:
                sizes.append(tuple(im.size))
        except OSError:
            sizes.append(None)
    by_size = Counter(sizes)
    page_size: dict[str, tuple] = {}             # every page's size: a photo of another page's very size is that page's
    for k in order:
        try:
            page_size[k] = tuple(json.loads((book.work / "layout" / f"{k}.json").read_text(encoding="utf-8"))["size"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    drift: list[float] = []                  # photo place minus expected place, of the pages found so far
    at_photo = {str(p): i for i, p in enumerate(photos)}
    seed = sorted((pos[k], at_photo[v["photo"]] - pos[k] * ratio) for k, v in found.items()
                  if isinstance(v, dict) and k in pos and v.get("photo") in at_photo)    # found by an earlier search
    cache: dict[int, Photo] = {}
    turned: dict[tuple, Photo] = {}
    out = {"found": 0, "pages": len(want), "photos": len(photos), "by_size": 0, "not_found": []}
    if progress:
        progress(0, len(want), "")
    try:
        for n, key in enumerate(want):
            try:
                lay = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out["not_found"].append(key)
                continue
            lines = text_lines(lay)
            last = drift[-5:] or [d for _, d in [x for x in seed if x[0] < pos.get(key, 0)][-5:] or seed[:5]]
            at = pos.get(key, 0) * ratio + (sorted(last)[len(last) // 2] if last else 0)
            near = [i for i in range(max(0, int(at) - WINDOW), min(len(photos), int(at) + WINDOW + 1))
                    if str(photos[i]) not in used]
            for i in list(cache):
                if i < int(at) - 2 * WINDOW:
                    del cache[i]
            for k in [k for k in turned if k[0] < int(at) - 2 * WINDOW]:
                del turned[k]
            got = None
            if len(lines) >= 3:
                for i in near:
                    if i not in cache:
                        try:
                            cache[i] = Photo(photos[i])
                        except (OSError, ValueError):
                            continue
                half = [[v / D for v in b] for b in lines]
                size = tuple(lay.get("size") or [])
                one = (1.0, 1.0, 0.0, 0.0)
                tried = []
                for i in near if as_is else []:
                    if i not in cache:
                        continue
                    if tuple(cache[i].size) == size:
                        ph = cache[i]
                    elif tuple(cache[i].size) == size[::-1]:      # taken sideways: turned either way
                        for turn in (90, 270):
                            if (i, turn) not in turned:
                                turned[(i, turn)] = Photo(photos[i], turn)
                        ph = max((turned[(i, t)] for t in (90, 270)), key=lambda p: score(p, half, one))
                    else:
                        continue
                    f = score(ph, half, one)
                    # a photo of a size no other photo has, where the lines lie on its ink: a page of dot
                    # leaders or of words set apart fits its lines less well, and its size alone tells
                    if f >= MIN_FIT or (by_size[tuple(cache[i].size)] == 1 and
                                        explained(ph, half, one) >= SAME_EXPLAINED):
                        tried.append((f, i, one, ph.turn))
                if not tried:
                    theirs = {page_size.get(order[j]) for j in range(max(0, pos[key] - WINDOW),
                                                                     min(len(order), pos[key] + WINDOW + 1))
                              if order[j] != key} - {size} if key in pos else set()
                    ranked = sorted(((rough(lay, lines, cache[i])[0], i) for i in near if i in cache
                                     and tuple(cache[i].size) not in theirs), reverse=True)
                    for _, i in ranked[:REFINE]:
                        f, tf = fit(lay, cache[i], lines, as_is=as_is)
                        tried.append((f, i, tf, 0))
                tried.sort(key=lambda t: -t[0])
                if tried and tried[0][0] >= MIN_FIT and (len(tried) < 2 or tried[0][0] - tried[1][0] >= MARGIN):
                    got = tried[0]
            if got is None:
                out["not_found"].append(key)
            else:
                f, i, tf, turn = got
                put_picture(book, key, photos[i], tf, turn)
                used.add(str(photos[i]))
                same_size = tuple(tf) == (1.0, 1.0, 0.0, 0.0)
                found[key] = {"photo": str(photos[i]), "fit": round(f, 3), "how": ("turned" if turn else "as it is") if same_size else "fitted",
                              "tf": [round(float(v), 4) for v in tf], **({"turned": turn} if turn else {})}
                out["found"] += 1
                out["by_size"] += same_size
                drift.append(i - pos.get(key, 0) * ratio)
            if progress:
                progress(n + 1, len(want), "")
        exact = sum(v.get("how") in ("as it is", "turned") for v in found.values() if isinstance(v, dict))
        if out["not_found"] and len(found) >= SIZE_MIN and exact >= SIZE_TELLS * len(found):
            got = _by_size(book, photos, sizes, out["not_found"], found, used, pos, ratio)
            for key, i, turn in got:
                put_picture(book, key, photos[i], (1.0, 1.0, 0.0, 0.0), turn)
                used.add(str(photos[i]))
                found[key] = {"photo": str(photos[i]), "fit": None, "how": "by size", "tf": [1.0, 1.0, 0.0, 0.0],
                              **({"turned": turn} if turn else {})}
                out["not_found"].remove(key)
                out["found"] += 1
                out["by_size"] += 1
    finally:
        if found:
            fp.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _by_size(book, photos: list, sizes: list, keys: list, found: dict, used: set, pos: dict,
             ratio: float) -> list[tuple]:
    """The last look for the pages KEYS (not found by their lines): each
    takes the one photo of its very size (or turned) among the photos
    within WINDOW of its place (as the pages found around it place it),
    when it is unused and no other page of KEYS within WINDOW pages has
    that size; a
    page with lines only when LONE_EXPLAINED of the photo's ink lies on
    them. Returns [(page key, photo index, turn)]."""
    at_photo = {str(p): i for i, p in enumerate(photos)}
    known = sorted((pos[k], at_photo[v["photo"]]) for k, v in found.items()
                   if isinstance(v, dict) and k in pos and v.get("photo") in at_photo)
    lays, out = {}, []
    for key in keys:
        try:
            lays[key] = json.loads((book.work / "layout" / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    one = (1.0, 1.0, 0.0, 0.0)
    for key, lay in lays.items():
        size, p = tuple(lay.get("size") or []), pos.get(key, 0)
        if len(size) != 2:
            continue
        near = sorted(known, key=lambda x: abs(x[0] - p))[:3]
        at = (sorted(i + (p - q) * ratio for q, i in near)[len(near) // 2]) if near else p * ratio
        same = [i for i in range(max(0, int(at) - WINDOW), min(len(photos), int(at) + WINDOW + 1))
                if sizes[i] in (size, size[::-1])]
        free = [i for i in same if str(photos[i]) not in used]
        rivals = [k for k, x in lays.items() if k != key and abs(pos.get(k, 0) - p) <= WINDOW
                  and tuple(x.get("size") or []) in (size, size[::-1])]
        if len(same) != 1 or len(free) != 1 or rivals:
            continue                             # a size the photos near share (one camera's photos) tells nothing
        i = free[0]
        lines = [[v / D for v in b] for b in text_lines(lay)]
        try:
            phs = [Photo(photos[i])] if sizes[i] == size else [Photo(photos[i], t) for t in (90, 270)]
        except (OSError, ValueError):
            continue
        ph = max(phs, key=lambda x: score(x, lines, one)) if lines else phs[0]
        if len(lines) >= 3 and explained(ph, lines, one) < LONE_EXPLAINED:
            continue
        out.append((key, i, ph.turn))
        used.add(str(photos[i]))
    return out


def said(r: dict) -> str:
    """What find_in_folder did, as a sentence for the window."""
    if not r["pages"]:
        return "Every page has its picture."
    s = (f"Pictures found for {r['found']} of the {r['pages']} pages without one, among {r['photos']} photos"
         + (f" ({r['found'] - r['by_size']} cut and scaled to fit the page)" if r["found"] - r["by_size"] else "")
         + ".")
    if r["not_found"]:
        nf = r["not_found"]
        s += f" Not found: {', '.join(nf[:8])}{'…' if len(nf) > 8 else ''}."
    return s
