"""Step 1: turn a scanned PDF (or images) into upright page images plus a
layout file listing every text segment, with its position and kind.

Kinds:
  text    -> translate
  keep    -> already in the target script (e.g. Hebrew verses); leave as is
  skip    -> noise inside photos/diagrams; leave as is
"""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

from . import layout as L

HEB = re.compile(r"[֐-׿]")
LAT = re.compile(r"[A-Za-z]")


def render_pdf(pdf: Path, out_dir: Path, dpi: int = 150, prefix: str | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = prefix or re.sub(r"\W+", "_", pdf.stem.strip()).strip("_").lower()
    paths = []
    with pymupdf.open(pdf) as doc:
        for i, page in enumerate(doc, 1):
            p = out_dir / f"{prefix}_{i:03d}.png"
            if not p.exists():
                page.get_pixmap(dpi=dpi).save(p)
            paths.append(p)
    return paths


def detect_rotation(img: Path) -> int:
    """Degrees (clockwise) tesseract says the image must be rotated to be upright."""
    try:
        o = subprocess.run(["tesseract", str(img), "-", "--psm", "0"],
                           capture_output=True, text=True, timeout=120).stdout
    except subprocess.TimeoutExpired:
        return 0
    m = re.search(r"Rotate: (\d+)", o)
    c = re.search(r"Orientation confidence: ([\d.]+)", o)
    if not m or (c and float(c.group(1)) < 1.0):
        return 0
    return int(m.group(1))


def skew_angle(im: Image.Image, max_deg: float = 4.0) -> float:
    """Small rotation (degrees, counter-clockwise) that makes text lines horizontal,
    found by maximising the sharpness of the horizontal projection profile."""
    import numpy as np
    g = im.convert("L")
    g.thumbnail((1200, 1200))
    a = np.array(g)
    ink = (a < np.percentile(a, 50) - 40)
    best, best_score = 0.0, -1.0
    src = Image.fromarray((ink * 255).astype("uint8"))
    for deg in np.arange(-max_deg, max_deg + 0.01, 0.25):
        prof = np.array(src.rotate(deg, resample=Image.NEAREST)).sum(1).astype(float)
        score = float(np.square(np.diff(prof)).sum())
        if score > best_score:
            best, best_score = float(deg), score
    return best


def upright(img: Path) -> int:
    """Rotate the image file in place; returns the rotation applied."""
    rot = detect_rotation(img)
    if rot:
        im = Image.open(img)
        im.rotate(-rot, expand=True).save(img)
        # a 90/270 guess is sometimes upside down: check once more
        if detect_rotation(img) == 180:
            Image.open(img).rotate(180).save(img)
            rot = (rot + 180) % 360
    im = Image.open(img).convert("RGB")
    sk = skew_angle(im)
    if abs(sk) >= 0.25:
        im.rotate(sk, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255)).save(img)
    return rot


@dataclass
class Line:
    bbox: list[int]
    text: str
    conf: float
    height: int
    body: float = 0.0  # type size: height of the middle 80% of the ink


@dataclass
class Segment:
    id: str
    kind: str
    bbox: list[int]
    lines: list[Line] = field(default_factory=list)
    text: str = ""
    he: str | None = None
    role: str = ""  # head / foot / heading, when the page shows it


def _ocr_tsv(img: Path, langs: str) -> list[dict]:
    for psm in ("3", "4"):
        try:
            out = subprocess.run(["tesseract", str(img), "-", "-l", langs, "--psm", psm, "tsv"],
                                 capture_output=True, text=True, timeout=600).stdout
            return list(csv.DictReader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE))
        except subprocess.TimeoutExpired:
            continue
    return []


def _union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def analyse(img: Path, langs: str = "eng+heb", keep_script: re.Pattern = HEB) -> dict:
    rows = _ocr_tsv(img, langs)
    gray = np.array(Image.open(img).convert("L"))
    ink = L.binarize(gray)
    words = [r for r in rows if r.get("level") == "5" and (r.get("text") or "").strip()]
    xh = 0.6 * float(np.median([int(r["height"]) for r in words])) if words else 25.0
    gut = L.gutter_mask(ink, xh, run=14.0)
    lines: dict[tuple, list[dict]] = {}
    for r in words:
        key = (int(r["block_num"]), int(r["par_num"]), int(r["line_num"]), 0)
        # OCR sometimes runs one line across a column gutter or the spine of
        # a two-page spread: cut it where the white between words is a gutter
        piece = max([k[3] for k in lines if k[:3] == key[:3]], default=0)
        key = key[:3] + (piece,)
        if key in lines:
            last = lines[key][-1]
            a = int(last["left"]) + int(last["width"])
            b = int(r["left"])
            y0 = min(int(last["top"]), int(r["top"]))
            y1 = max(int(last["top"]) + int(last["height"]), int(r["top"]) + int(r["height"]))
            # the spine of a spread, or a wide channel between columns (word
            # spaces in justified photos line up into short rivers: not enough)
            W = gray.shape[1]
            spine = a < 0.62 * W and b > 0.38 * W
            if (b - a > (1.2 if spine else 3.0) * xh) and L.is_gutter(gut, y0, y1, a, b):
                key = key[:3] + (piece + 1,)
        lines.setdefault(key, []).append(r)

    # build lines
    built = []
    for key in sorted(lines):
        ws = lines[key]
        # words OCR is unsure of at the ends of a line are usually handwriting
        # (pencil brackets, page notes) or specks: keep them out of the box so
        # they are not erased
        def gap(a, b):
            return int(b["left"]) - (int(a["left"]) + int(a["width"]))
        while (len(ws) > 1 and float(ws[-1]["conf"]) < 30 and
               gap(ws[-2], ws[-1]) > 1.5 * int(ws[-2]["height"])):
            ws = ws[:-1]
        while (len(ws) > 1 and float(ws[0]["conf"]) < 30 and
               gap(ws[0], ws[1]) > 1.5 * int(ws[1]["height"])):
            ws = ws[1:]
        boxes = [[int(w["left"]), int(w["top"]), int(w["left"]) + int(w["width"]),
                  int(w["top"]) + int(w["height"])] for w in ws]
        text = " ".join(w["text"] for w in ws)
        conf = sum(float(w["conf"]) for w in ws) / len(ws)
        bb = _union(boxes)
        # line height from the median word height (robust to descenders)
        hs = sorted(b[3] - b[1] for b in boxes)
        built.append((key, Line(bb, text, conf, hs[len(hs) // 2], L.body_height(ink, bb))))
    # gutter pieces of one OCR line: read each column on its own
    built.sort(key=lambda kl: (kl[0][:2], kl[0][3], kl[0][2]))

    # group lines into segments: same block+paragraph, similar size, same script
    segs: list[Segment] = []
    prev_key = None
    for idx, (key, ln) in enumerate(built):
        n_keep = len(keep_script.findall(ln.text))
        n_lat = len(LAT.findall(ln.text))
        kind = "keep" if n_keep >= 3 and n_keep >= 0.3 * (n_keep + n_lat) else "text"
        if n_lat + n_keep < 2 or ln.conf < 45:
            kind = "skip"
        cur = segs[-1] if segs else None
        # garbled tail of a verse (OCR read Hebrew as Latin junk)
        if (kind == "text" and cur and cur.kind == "keep" and ln.conf < 75 and
                ln.bbox[1] - cur.lines[-1].bbox[3] < 0.5 * ln.height):
            kind = "keep"
        same_par = prev_key is not None and key[:2] == prev_key[:2]
        gap = ln.bbox[1] - cur.lines[-1].bbox[3] if cur else 0
        h_overlap = cur and min(ln.bbox[2], cur.bbox_x1) - max(ln.bbox[0], cur.bbox_x0) > 0.3 * (ln.bbox[2] - ln.bbox[0])
        nxt = built[idx + 1][1].bbox if idx + 1 < len(built) and built[idx + 1][0][:2] == key[:2] else None
        col_change = cur and same_par and L.column_break(cur.lines[-1].bbox, ln.bbox, nxt, ln.height)
        if (cur and cur.kind == kind and h_overlap and not col_change and
                ((0.75 < ln.height / max(1, cur.lines[-1].height) < 1.33 and
                  same_par and gap < 1.2 * ln.height) or
                 (0.5 < ln.height / max(1, cur.lines[-1].height) < 2 and gap < 0.25 * ln.height))):
            cur.lines.append(ln)
        else:
            segs.append(Segment(id="", kind=kind, bbox=[], lines=[ln]))
            cur = segs[-1]
        cur.bbox_x0 = min(l.bbox[0] for l in cur.lines)
        cur.bbox_x1 = max(l.bbox[2] for l in cur.lines)
        prev_key = key
    # a garbled line sandwiched between two 'keep' lines is part of the verse
    for i in range(1, len(segs) - 1):
        if (segs[i].kind == "text" and segs[i - 1].kind == "keep" and segs[i + 1].kind == "keep"
                and HEB.search(segs[i].text or " ".join(l.text for l in segs[i].lines))):
            segs[i].kind = "keep"
    for i, s in enumerate(segs, 1):
        s.__dict__.pop("bbox_x0", None); s.__dict__.pop("bbox_x1", None)
        s.id = f"s{i}"
        s.bbox = _union([l.bbox for l in s.lines])
        s.text = " ".join(l.text for l in s.lines).replace("- ", "")
    w, h = Image.open(img).size
    out = [asdict(s) for s in segs]
    # pages are often photographed as two-page spreads: heads and feet per half
    for half in (lambda b: (b[0] + b[2]) / 2 < w / 2, lambda b: (b[0] + b[2]) / 2 >= w / 2):
        side = [s for s in out if half(s["bbox"]) and s["kind"] != "skip"]
        L.mark_head_foot(side, h)
        L.mark_headings(side)
    text_lines = [l for s in out if s["kind"] == "text" for l in s["lines"]]
    body = L.main_size([l["body"] for l in text_lines],
                       [l["bbox"][2] - l["bbox"][0] for l in text_lines])
    return {"image": img.name, "size": [w, h], "body_size": round(body, 1), "segments": out}


def extract(inputs: list[Path], work: Path, dpi: int = 150, langs: str = "eng+heb") -> list[Path]:
    pages_dir = work / "pages"
    layout_dir = work / "layout"
    layout_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for src in inputs:
        imgs = render_pdf(src, pages_dir, dpi) if src.suffix.lower() == ".pdf" else [src]
        for img in imgs:
            lp = layout_dir / (img.stem + ".json")
            if lp.exists():
                out.append(lp)
                continue
            upright(img)
            data = analyse(img, langs)
            data["source"] = src.name
            lp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            out.append(lp)
            print(f"extracted {img.name}: {len(data['segments'])} segments", flush=True)
    return out
