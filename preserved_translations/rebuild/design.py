"""The book's design, read from all its pages at once: the trim size, one
type size per kind of text (so every page agrees), and one clean copy of
each ornament (the header band, the footer band, the fleurons between
sections are the same on every page: the sharpest copy is used everywhere).
"""
from __future__ import annotations

import hashlib

import cv2
import numpy as np

# common trim sizes, in points (width, height)
TRIMS = {
    "17x24 cm": (481.9, 680.3), "16x23 cm": (453.5, 652.0), "15x22 cm": (425.2, 623.6),
    "14x21 cm": (396.9, 595.3), "A5": (419.5, 595.3), "A4": (595.3, 841.9), "6x9 in": (432.0, 648.0),
    "5.5x8.5 in": (396.0, 612.0), "7x10 in": (504.0, 720.0), "8.5x11 in": (612.0, 792.0),
    "12x17 cm": (340.2, 481.9), "19x26 cm": (538.6, 737.0), "21x30 cm": (595.3, 850.4),
}
BODY_PT = 11.0     # the size most seforim set their main text at (Frank Ruehl ~ 11-12 pt)


def page_halves(model: dict) -> list[tuple[int, int]]:
    return [tuple(h) for h in model.get("halves") or [(0, model["size"][0])]]


def choose_trim(models: list[dict], letter_body: float, want: str = "auto") -> tuple[str, tuple]:
    """The trim size whose shape matches the scans, and whose scale gives
    the main text a usual type size."""
    if want != "auto" and want in TRIMS:
        return want, TRIMS[want]
    ratios, ems = [], []
    for m in models:
        H = m["size"][1]
        for a, b in page_halves(m):
            ratios.append((b - a) / H)
            ems.append((b - a, m["body_px"] / letter_body))
    if not ratios:
        return "A5", TRIMS["A5"]
    r = float(np.median(ratios))
    best = None
    for name, (w, h) in TRIMS.items():
        shape = abs(w / h - r) / r
        # type size the main text would get on this trim
        pts = [em * w / wpx for wpx, em in ems]
        size = float(np.median(pts))
        score = shape * 6 + abs(np.log(size / BODY_PT))
        if best is None or score < best[0]:
            best = (score, name)
    return best[1], TRIMS[best[1]]


def _cluster(values: list[float], tol: float = 0.08) -> list[float]:
    vs = sorted(values)
    groups: list[list[float]] = []
    for v in vs:
        if groups and v <= groups[-1][0] * (1 + 2 * tol):
            groups[-1].append(v)
        else:
            groups.append([v])
    return [float(np.median(g)) for g in groups if g]


def type_sizes(models: list[dict], scale_of) -> dict:
    """Per role, the book's sizes (letter body heights in points): every
    text item is later set at the one of these nearest its own size."""
    by: dict[str, list[float]] = {}
    for m in models:
        for it in m["items"]:
            if it["type"] == "text":
                by.setdefault(it["role"], []).append(it["size_px"] * scale_of(m, it))
    return {role: _cluster(v) for role, v in by.items()}


def snap(v: float, choices: list[float]) -> float:
    if not choices:
        return v
    c = min(choices, key=lambda c: abs(c - v))
    return c if abs(c - v) <= 0.18 * c else v


# ------------------------------------------------------------------ artwork
def clean_art(rgb: np.ndarray, box, paper, holes=(), ink: np.ndarray | None = None) -> np.ndarray:
    """A cut of the scan, with the paper made white (and the colour of the
    print kept), and text inside it (a framed title) painted out."""
    x0, y0, x1, y1 = box
    crop = rgb[y0:y1, x0:x1].astype(np.float32)
    if holes:
        mask = np.zeros(crop.shape[:2], np.uint8)
        g = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
        for hx0, hy0, hx1, hy1 in holes:
            a, b = max(0, hx0 - x0 - 3), max(0, hy0 - y0 - 3)
            c, d = min(x1 - x0, hx1 - x0 + 3), min(y1 - y0, hy1 - y0 + 3)
            sub = g[b:d, a:c]
            if sub.size:
                # the letters: darker than the background around them
                thr = np.percentile(sub, 60) - 25
                mask[b:d, a:c] = (sub < thr).astype(np.uint8) * 255
        mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
        crop = cv2.inpaint(crop.astype(np.uint8), mask, 5, cv2.INPAINT_TELEA).astype(np.float32)
    white = np.maximum(np.array(paper, np.float32), 120)
    out = np.clip(crop * (255.0 / white), 0, 255)
    # paper noise to pure white
    lum = out.mean(axis=2)
    out[lum > 232] = 255
    return out.astype(np.uint8)


def signature(img: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    s = cv2.resize(g, (64, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    s -= s.mean()
    n = np.linalg.norm(s)
    return s / n if n else s


def sharpness(img: np.ndarray) -> float:
    return float(cv2.Laplacian(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), cv2.CV_32F).var())


class ArtLibrary:
    """Ornaments seen on many pages, kept once: each new cut is compared
    with the ones already kept (same shape and size, same look); the
    sharpest copy of a group is the one every page uses."""

    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.groups: list[dict] = []

    def add(self, img: np.ndarray, kind: str) -> str:
        h, w = img.shape[:2]
        sig = signature(img)
        sh = sharpness(img)
        if kind in ("ornament", "frame", "band"):
            for g in self.groups:
                gw, gh = g["size"]
                if abs(w / h - gw / gh) > 0.08 * (gw / gh) or abs(w - gw) > 0.12 * gw:
                    continue
                if float((sig * g["sig"]).sum()) > 0.82:
                    g["count"] += 1
                    if sh > g["sharp"]:
                        g["sharp"] = sh
                        self._save(g["id"], img)
                    return g["id"]
        aid = "a" + hashlib.sha1(img.tobytes()[:65536] + bytes(str((w, h, len(self.groups))), "ascii")).hexdigest()[:10]
        self.groups.append({"id": aid, "size": (w, h), "sig": sig, "sharp": sh, "count": 1, "kind": kind})
        self._save(aid, img)
        return aid

    def _save(self, aid: str, img: np.ndarray) -> None:
        from PIL import Image
        Image.fromarray(img).save(self.folder / f"{aid}.png")

    def path(self, aid: str):
        return self.folder / f"{aid}.png"
