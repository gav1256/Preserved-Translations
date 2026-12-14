"""Objective score for the clean rebuild, on synthetic pages with exact truth.

    python tools/eval_rebuild.py run --syn SYN_DIR --out OUT_DIR
        reads the pages of each book in SYN_DIR with sefer_ocr, rebuilds them
        and prints one table (one column per book); OUT_DIR/summary.json
    python tools/eval_rebuild.py score --work WORK --gt SYN_DIR/<book>
        scores one work folder that is already rebuilt

SYN_DIR is the output of sefer-scanner's tools/layout_corpus/synth.py
(<book>/pNNN.jpg + pNNN.gt.json; lines: text, bbox, stream, para, role,
size, font). See tools/README.md.

Four layers are scored apart, so a loss is blamed on the right stage:
  ocr      layout lines vs ground truth (what the rebuild was given)
  model    page model (analyze.py): roles, columns, alignment
  pdf      the PDF's own text layer and its rendered pixels vs ground truth
  docx     paragraphs, order, fonts, page numbers and direction of the Word file
With --translation, also the translated rebuild: the size its page-for-page
layout comes out at, and the flowing edition (flow_eval: all the text there,
in order, at a reading size).

No network, no model: PyMuPDF, numpy, OpenCV only. Nothing from the books
is kept in this repository: the pages and the truth stay in SYN_DIR.
"""
from __future__ import annotations

import argparse
import json
import re
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pymupdf

LETTER_BODY = {"frank": 0.59, "david": 0.55, "rashi": 0.66, "taamey": 0.60}
NIKKUD = re.compile(r"[֑-ׇ]")


def lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return len(a) + len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def norm(t: str, keep_points: bool = False) -> str:
    t = t.replace(" ", " ").replace(" ", " ").replace(" ", " ")
    t = re.sub(r"[‎‏‪-‮⁦-⁩]", "", t)
    if not keep_points:
        t = NIKKUD.sub("", t)
    return " ".join(t.split())


def iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    i = w * h
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i)


def match(gt: list[dict], got: list[dict], thr: float = 0.25) -> list[tuple[int, int, float]]:
    """Greedy one-to-one match of line boxes by IoU."""
    pairs = sorted(((iou(g["bbox"], o["bbox"]), i, j) for i, g in enumerate(gt) for j, o in enumerate(got)),
                   reverse=True)
    used_g, used_o, out = set(), set(), []
    for v, i, j in pairs:
        if v < thr:
            break
        if i in used_g or j in used_o:
            continue
        used_g.add(i)
        used_o.add(j)
        out.append((i, j, v))
    return out


def lis(seq: list[int]) -> int:
    import bisect
    tails: list[int] = []
    for v in seq:
        k = bisect.bisect_left(tails, v)
        if k == len(tails):
            tails.append(v)
        else:
            tails[k] = v
    return len(tails)


def font_class(name: str) -> tuple[str, bool]:
    n = name.lower()
    bold = any(k in n for k in ("bold", "black"))
    if "rashi" in n:
        return "rashi", bold
    if "notoserifhebrew" in n.replace(" ", ""):
        return "taamey", bold
    if "david" in n:
        return "david", bold
    return "frank", bold


def pdf_lines(page, s: float, ox: float, oy: float) -> list[dict]:
    """Text lines of a PDF page in the scan's pixel frame, in the order the
    PDF gives them (the order a copy or a screen reader gets)."""
    out = []
    for b in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for l in b.get("lines", []):
            sp = [x for x in l["spans"] if x["text"].strip()]
            if not sp:
                continue
            x0 = min(x["bbox"][0] for x in sp)
            x1 = max(x["bbox"][2] for x in sp)
            # ink box: baseline minus/plus the type size (span boxes carry the font's full ascent)
            base = float(np.median([x["origin"][1] for x in sp]))
            size = float(np.median([x["size"] for x in sp]))
            fonts = [x["font"] for x in sp]
            main = max(set(fonts), key=fonts.count)
            out.append({"text": "".join(x["text"] for x in l["spans"]), "size_pt": size, "font": main,
                        "bbox": [(x0 - ox) / s, (base - 0.75 * size - oy) / s, (x1 - ox) / s, (base + 0.2 * size - oy) / s],
                        "base": (base - oy) / s, "size_px": size / s})
    return out


def ink(gray: np.ndarray) -> np.ndarray:
    return gray < 150


def density(mask: np.ndarray, cell: int = 16) -> np.ndarray:
    h, w = mask.shape
    m = mask[:h // cell * cell, :w // cell * cell].astype(np.float32)
    return m.reshape(h // cell, cell, w // cell, cell).mean(axis=(1, 3))


def page_eval(gt: dict, lay: dict, model: dict, page, W: float, H: float) -> dict:
    pw, ph = model["size"]
    s = min(W / pw, H / ph)
    ox, oy = (W - pw * s) / 2, (H - ph * s) / 2
    gl = gt["lines"]
    r: dict = {"gt_lines": len(gl)}

    # ---------------- ocr layer
    ol = [dict(l, role=sg.get("role") or "body", seg=sg["id"]) for sg in lay["segments"] for l in sg["lines"]]
    m = match(gl, ol)
    r["ocr_line_recall"] = len(m) / max(1, len(gl))
    e = sum(lev(norm(gl[i]["text"]), norm(ol[j]["text"])) for i, j, _ in m)
    n = sum(len(norm(gl[i]["text"])) for i, j, _ in m)
    r["ocr_cer"] = e / max(1, n)

    # ---------------- model layer (roles, alignment)
    ml = [dict(l, role=it["role"], align=it.get("align"), col=it.get("column")) for it in model["items"]
          if it["type"] == "text" for l in it["lines"]]
    mm = match(gl, ml)
    role_map = {"coltitle": ("heading", "head", "title"), "body": ("body", "small", "footnote"),
                "head": ("head",), "pageno": ("pageno",), "heading": ("heading", "title")}
    ok = sum(ml[j]["role"] in role_map.get(gl[i]["role"], (gl[i]["role"],)) for i, j, _ in mm)
    r["model_line_recall"] = len(mm) / max(1, len(gl))
    r["role_acc"] = ok / max(1, len(mm))
    by_role: dict = {}
    for i, j, _ in mm:
        d = by_role.setdefault(gl[i]["role"], [0, 0])
        d[0] += ml[j]["role"] in role_map.get(gl[i]["role"], (gl[i]["role"],))
        d[1] += 1
    r["role_acc_by"] = {k: [v[0], v[1]] for k, v in by_role.items()}
    r["art_items"] = sum(1 for it in model["items"] if it["type"] != "text")

    # ---------------- pdf layer
    pl = pdf_lines(page, s, ox, oy)
    r["pdf_lines"] = len(pl)
    r["line_count_ratio"] = len(pl) / max(1, len(gl))
    pm = match(gl, pl)
    r["pdf_line_recall"] = len(pm) / max(1, len(gl))
    r["pdf_line_precision"] = len(pm) / max(1, len(pl))
    r["pdf_iou"] = float(np.mean([v for _, _, v in pm])) if pm else 0.0
    e = n = e_rev = 0
    xerr, yerr, ratios, fam_ok, bold_ok, fam_by = [], [], [], 0, 0, {}
    for i, j, _ in pm:
        g, p = gl[i], pl[j]
        a, b = norm(g["text"]), norm(p["text"])
        e += lev(a, b)
        e_rev += lev(a, b[::-1])
        n += len(a)
        gw = g["bbox"][2] - g["bbox"][0]
        xerr.append((abs(g["bbox"][0] - p["bbox"][0]) + abs(g["bbox"][2] - p["bbox"][2])) / max(1, gw))
        yerr.append(abs(g["bbox"][3] - p["base"]) / max(1, g["size"]))
        gf = (g.get("font") or "frank").split("_")[0]
        pf, pb = font_class(p["font"])
        ratios.append(p["size_px"] / g["size"])
        # square type is one class: the synthetic pages set pointed verses ("taamey") in Frank Ruehl
        same = pf == gf or {pf, gf} <= {"frank", "david", "taamey"}
        fam_ok += same
        d = fam_by.setdefault(gf, [0, 0])
        d[0] += same
        d[1] += 1
        bold_ok += pb == (g.get("font") or "").endswith("_b")
    r["pdf_cer"] = e / max(1, n)                 # text layer of the PDF vs truth (OCR + rebuild)
    r["pdf_cer_if_reversed"] = e_rev / max(1, n)  # low = the layer stores visual, not logical, order
    r["x_extent_err"] = float(np.median(xerr)) if xerr else None
    r["baseline_err_em"] = float(np.median(yerr)) if yerr else None
    r["size_ratio_med"] = float(np.median(ratios)) if ratios else None
    r["size_ratio_iqr"] = float(np.subtract(*np.percentile(ratios, [75, 25]))) if ratios else None
    r["size_within_10pct"] = float(np.mean([abs(x / np.median(ratios) - 1) < 0.10 for x in ratios])) if ratios else None
    r["font_family_acc"] = fam_ok / max(1, len(pm))
    r["font_family_by"] = fam_by
    r["bold_acc"] = bold_ok / max(1, len(pm))
    # rebuild-only loss: PDF text vs the OCR text it was given
    om = match(ol, pl)
    e = sum(lev(norm(ol[i]["text"], True), norm(pl[j]["text"], True)) for i, j, _ in om)
    n = sum(len(norm(ol[i]["text"], True)) for i, j, _ in om)
    r["rebuild_cer_vs_ocr"] = e / max(1, n)
    r["ocr_lines_lost_in_pdf"] = 1 - len(om) / max(1, len(ol))
    # copy order: within each ground-truth stream, do the PDF's lines come in the truth's order?
    pos = {i: j for i, j, _ in pm}
    tot = keep = adj = adj_n = 0
    for st in sorted({g["stream"] for g in gl}):
        if st == "head":
            continue
        seq = [pos[i] for i, g in enumerate(gl) if g["stream"] == st and i in pos]
        if len(seq) < 2:
            continue
        tot += len(seq)
        keep += lis(seq)
        adj += sum(1 for a, b in zip(seq, seq[1:]) if b == a + 1)
        adj_n += len(seq) - 1
    r["copy_order_lis"] = keep / max(1, tot)       # 1.0 = every stream's lines in order
    r["copy_adjacent"] = adj / max(1, adj_n)       # 1.0 = a stream's lines are never interleaved with another's
    # whole-page plain text, as a copy-all gives it
    plain = norm(page.get_text("text"))
    truth_words = norm(" ".join(g["text"] for g in gl)).split()
    got_words = plain.split()
    from collections import Counter
    inter = sum((Counter(truth_words) & Counter(got_words)).values())
    pr, rc = inter / max(1, len(got_words)), inter / max(1, len(truth_words))
    r["word_f1"] = 2 * pr * rc / max(1e-9, pr + rc)
    # phrase search, as a reader's Ctrl+F does it: two neighbouring words of each truth line
    hit = tried = 0
    for g in gl[::3]:
        ws = norm(g["text"]).split()
        if len(ws) < 4:
            continue
        tried += 1
        hit += bool(page.search_for(" ".join(ws[1:3])))
    r["phrase_search_hit"] = hit / max(1, tried)
    r["hair_spaces_in_text"] = page.get_text("text").count(" ") + page.get_text("text").count(" ")

    # ---------------- pixels
    pix = page.get_pixmap(matrix=pymupdf.Matrix(1 / s, 1 / s), colorspace=pymupdf.csGRAY)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    x0, y0 = int(round(ox / s)), int(round(oy / s))
    img = img[y0:y0 + ph, x0:x0 + pw]
    src = cv2.imread(str(gt["_image"]), cv2.IMREAD_GRAYSCALE)
    hh, ww = min(img.shape[0], src.shape[0]), min(img.shape[1], src.shape[1])
    a, b = ink(src[:hh, :ww]), ink(img[:hh, :ww])
    da, db = density(a), density(b)
    r["ink_ratio"] = float(b.mean() / max(1e-9, a.mean()))     # 1.0 = same blackness (weight and size)
    r["density_corr"] = float(np.corrcoef(da.ravel(), db.ravel())[0, 1])
    occ_a, occ_b = da > 0.02, db > 0.02
    r["occupancy_iou"] = float((occ_a & occ_b).sum() / max(1, (occ_a | occ_b).sum()))
    return r


def docx_eval(path: Path, gts: list[dict]) -> dict:
    z = zipfile.ZipFile(path)
    xml = z.read("word/document.xml").decode("utf-8")
    paras = re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S)
    texts, bidi = [], 0
    for p in paras:
        t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))
        if t.strip():
            texts.append(norm(t))
            bidi += "<w:bidi/>" in p
    gt_paras: dict = {}
    for k, g in enumerate(gts):
        for l in g["lines"]:
            if l["stream"] != "head":
                gt_paras.setdefault((k, l["para"]), []).append(l["text"])
    truth = [norm(" ".join(v)) for v in gt_paras.values()]
    from collections import Counter
    tw, gw = " ".join(truth).split(), " ".join(texts).split()
    inter = sum((Counter(tw) & Counter(gw)).values())
    pr, rc = inter / max(1, len(gw)), inter / max(1, len(tw))
    # order: each truth paragraph's best docx paragraph (by shared words); are they increasing?
    sets = [set(t.split()) for t in texts]
    seq = []
    for t in truth:
        ws = set(t.split())
        if len(ws) < 4:
            continue
        sc = [len(ws & s_) / max(1, len(ws | s_)) for s_ in sets]
        j = int(np.argmax(sc))
        if sc[j] > 0.3:
            seq.append(j)
    files = z.namelist()
    styles = z.read("word/styles.xml").decode("utf-8") if "word/styles.xml" in files else ""
    start = re.search(r'<w:pgNumType[^>]*w:start="(\d+)"', xml)
    fmt = re.search(r'<w:pgNumType[^>]*w:fmt="(\w+)"', xml)
    gt_no = next((norm(l["text"]) for l in gts[0]["lines"] if l["role"] == "pageno"), None) if gts else None
    extra = {"sect_bidi": len(re.findall(r"<w:sectPr(?:(?!</w:sectPr>).)*<w:bidi/>", xml, flags=re.S)),
             "page_start": int(start.group(1)) if start else None, "page_fmt": fmt.group(1) if fmt else None,
             "gt_first_pageno": gt_no,
             "rashi_face": "Rashi" in xml or 'w:val="PTCommentary"' in xml,
             "paragraph_styles": sorted(set(re.findall(r'<w:pStyle w:val="([^"]+)"', xml))),
             "distinct_sizes": len(set(re.findall(r'<w:sz w:val="(\d+)"', xml + styles)))}
    return {**extra, "docx_paragraphs": len(texts), "gt_paragraphs": len(truth),
            "para_count_ratio": len(texts) / max(1, len(truth)),
            "docx_word_f1": 2 * pr * rc / max(1e-9, pr + rc),
            "para_matched": len(seq) / max(1, sum(1 for t in truth if len(set(t.split())) >= 4)),
            "para_order_lis": lis(seq) / max(1, len(seq)),
            "bidi_share": bidi / max(1, len(texts)),
            "sections": xml.count("<w:sectPr"), "column_breaks": xml.count('w:type="column"'),
            "footnotes_part": "word/footnotes.xml" in files,
            "embedded_fonts": sum(1 for f in files if f.endswith(".odttf")),
            "bytes": path.stat().st_size}


KEYS = ("ocr_line_recall", "ocr_cer", "model_line_recall", "role_acc", "pdf_line_recall", "pdf_line_precision",
        "line_count_ratio", "pdf_iou", "x_extent_err", "baseline_err_em", "size_ratio_med", "size_ratio_iqr",
        "size_within_10pct", "font_family_acc", "bold_acc", "pdf_cer", "pdf_cer_if_reversed",
        "rebuild_cer_vs_ocr", "ocr_lines_lost_in_pdf", "copy_order_lis", "copy_adjacent", "word_f1",
        "phrase_search_hit", "hair_spaces_in_text", "ink_ratio", "density_corr", "occupancy_iou")


def body_pt(pdf: Path) -> dict:
    """The type size most of the text of a PDF is set in (by characters),
    and the share of its text under 8 pt: how readable a translation is."""
    doc = pymupdf.open(pdf)
    sizes: dict = {}
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]:
                    n = len(sp["text"].strip())
                    if n:
                        sizes[round(sp["size"], 1)] = sizes.get(round(sp["size"], 1), 0) + n
    tot = sum(sizes.values())
    if not tot:
        return {"dominant_pt": None, "under_8pt": None}
    return {"dominant_pt": max(sizes, key=sizes.get), "under_8pt": sum(v for k, v in sizes.items() if k < 8) / tot}


def flow_eval(work: Path) -> dict:
    """The flowing edition of a translated rebuild (clean/translation/flow.pdf,
    flow.docx) against the translation it was given: is every word there, in
    reading order, at what size, on how many pages, with anything cut off.

    The text expected: per printed page, the main stream's paragraphs, then
    each other stream's (the rule flow.py documents), from the layout and the
    translations alone. The PDF's text: its dark spans (the running head, the
    page numbers, the margin notes and the notes' labels are grey)."""
    out = work / "clean" / "translation"
    rep = json.loads((out / "flow-report.json").read_text(encoding="utf-8"))
    paras: list[str] = []
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text(encoding="utf-8"))
        tr = json.loads((work / "translations" / lp.name).read_text(encoding="utf-8"))
        segs = {sg["id"]: sg for sg in lay["segments"]}
        by_id = {p_["id"]: p_ for p_ in lay["paragraphs"]}
        streams = [st for st in lay["streams"] if st.get("level", 0) != -1]
        for st in sorted(streams, key=lambda st: st.get("level", 0) != 0):   # main text first (stable)
            for pid in st["paragraphs"]:
                for sid in by_id[pid]["segs"]:
                    sg = segs.get(sid)
                    if sg is None or sg.get("role") in ("head", "pageno", "foot") or sg.get("kind") == "skip":
                        continue
                    t = norm(str(tr.get(sid) or sg.get("text") or "").replace("**", ""))
                    if t:
                        paras.append(t)
    doc = pymupdf.open(out / "flow.pdf")
    x0, y0, x1, y1 = rep["text_block"]
    got, sizes, outside, marks = [], {}, 0, []
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]:
                    t = sp["text"].strip()
                    if not t:
                        continue
                    if sp["color"] != 0x141414:
                        if re.fullmatch(r"\[(p\. \w+|scan \d+)\]", t):
                            marks.append((page.number + 1, t))
                        continue
                    got.append(t)
                    sizes[round(sp["size"], 1)] = sizes.get(round(sp["size"], 1), 0) + len(t)
                    bb = sp["bbox"]
                    outside += bb[0] < x0 - 1.5 or bb[2] > x1 + 1.5 or bb[1] < y0 - 12 or bb[3] > y1 + 6
    text, want = norm(" ".join(got)), " ".join(paras)
    tot = sum(sizes.values()) or 1
    try:
        from rapidfuzz.distance import Levenshtein
        cer = Levenshtein.distance(text, want) / max(1, len(want))
    except ImportError:      # word by word: slower, and a wrong word counts whole
        cer = lev(" ".join(text.split()), want) / max(1, len(want)) if len(want) < 4000 else None
    # reading order: where each expected paragraph starts in the PDF's text
    pos = []
    for t in paras:
        i = text.find(t[:40])
        pos.append(i)
    found = [i for i in pos if i >= 0]
    res = {"flow_pages": doc.page_count, "source_pages": rep["source_pages"],
           "body_pt": max(sizes, key=sizes.get) if sizes else None, "min_pt": min(sizes) if sizes else None,
           "under_8pt": sum(v for k, v in sizes.items() if k < 8) / tot,
           "text_cer": cer, "paragraphs_found": len(found) / max(1, len(paras)),
           "order_lis": lis(found) / max(1, len(found)), "spans_outside_block": int(outside),
           "lines_set_smaller": rep.get("lines_set_smaller"), "source_marks": len(marks),
           "search_hit": None}
    # a phrase of the translation is found by the viewer's own search
    probes = [" ".join(t.split()[2:5]) for t in paras if len(t.split()) >= 6][:60]
    if probes:
        res["search_hit"] = sum(any(pg.search_for(q) for pg in doc) for q in probes) / len(probes)
    dx = out / "flow.docx"
    if dx.exists():
        import zipfile
        z = zipfile.ZipFile(dx)
        xml = z.read("word/document.xml").decode("utf-8")
        ps = re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S)
        style = lambda p_: (re.search(r'<w:pStyle w:val="([^"]+)"', p_) or [None, ""])[1]  # noqa: E731
        body = [p_ for p_ in ps if style(p_) not in ("PTFlowNoteLabel",)]
        dtext = norm(" ".join("".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", re.sub(
            r'<w:r>(?:(?!</w:r>).)*?<w:rStyle w:val="PTSourcePage"/>.*?</w:r>', "", p_, flags=re.S))) for p_ in body))
        import html as _html
        dtext = norm(_html.unescape(dtext))
        a, b_ = dtext.split(), want.split()
        from collections import Counter
        common = sum((Counter(a) & Counter(b_)).values())
        res.update({"docx_word_f1": 2 * common / max(1, len(a) + len(b_)),
                    "docx_headings": sum(style(p_).startswith(("Heading", "Title")) for p_ in ps),
                    "docx_paragraphs": len(ps), "docx_source_marks": xml.count('w:val="PTSourcePage"'),
                    "docx_footnotes_part": "word/footnotes.xml" in z.namelist()
                    and "<w:footnoteReference" in xml})
    return res


def score(work: Path, gt_dir: Path, text: str = "original", json_out: Path | None = None, quiet: bool = False) -> dict:
    a = argparse.Namespace(work=work, gt=gt_dir, text=text, json=json_out)
    pdf = a.work / "clean" / a.text / "book.pdf"
    doc = pymupdf.open(pdf)
    stems = sorted(p.stem for p in (a.work / "layout").glob("*.json"))
    pages, gts = [], []
    for k, stem in enumerate(stems):
        gt = json.loads((a.gt / f"{stem}.gt.json").read_text(encoding="utf-8"))
        gt["_image"] = a.gt / f"{stem}.jpg"
        lay = json.loads((a.work / "layout" / f"{stem}.json").read_text(encoding="utf-8"))
        model = json.loads((a.work / "rebuild" / "models" / f"{stem}.json").read_text(encoding="utf-8"))
        if len(model.get("halves") or [0]) > 1 or k >= len(doc):
            print(f"{stem}: split as a spread ({model.get('halves')}), skipped")
            continue
        pg = doc[k]
        r = page_eval(gt, lay, model, pg, pg.rect.width, pg.rect.height)
        r["stem"] = stem
        pages.append(r)
        gts.append(gt)
    keys = [k for k, v in pages[0].items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    mean = {k: float(np.mean([p[k] for p in pages if p.get(k) is not None])) for k in keys}
    fonts = {f[3] for i in range(len(doc)) for f in doc.get_page_fonts(i)}
    out = {"book": a.gt.name, "pages": len(pages), "mean": mean,
           "pdf": {"bytes": pdf.stat().st_size, "bytes_per_page": pdf.stat().st_size / max(1, len(doc)),
                   "fonts": sorted(fonts), "page_pt": [doc[0].rect.width, doc[0].rect.height]},
           "per_page": pages}
    cat = doc.pdf_catalog()
    out["pdf"].update({"title": (doc.metadata or {}).get("title") or "",
                       "lang": doc.xref_get_key(cat, "Lang")[1] if doc.xref_get_key(cat, "Lang")[0] != "null" else "",
                       "r2l": "R2L" in doc.xref_get_key(cat, "ViewerPreferences")[1],
                       "page_labels": [doc[i].get_label() for i in range(min(3, len(doc)))]})
    dx = a.work / "clean" / a.text / "book.docx"
    if dx.exists():
        out["docx"] = docx_eval(dx, gts)
    if a.json:
        a.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        print(f"== {out['book']} ({len(pages)} pages)")
        for k in KEYS:
            print(f"  {k:24s} {mean[k]:.3f}")
        print("  pdf", {k: v for k, v in out["pdf"].items() if k != "fonts"}, len(out["pdf"]["fonts"]), "fonts")
        if "docx" in out:
            print("  docx", out["docx"])
    return out


WORDS = ("the of and to in is that it was for on are as with his they at be this from have or by one had not but "
         "what all were when we there can an your which their said if do will each about how up out them then she "
         "many some so these would other into has more her two like him see time could no make than first been").split()


def fake_translation(work: Path, factor: float = 1.8, seed: int = 3) -> None:
    """A made-up English translation of every paragraph, `factor` times its
    length in characters (Hebrew into English grows about that much): the
    fit of a translated page can be measured with no translator."""
    import random
    rng = random.Random(seed)
    (work / "translations").mkdir(exist_ok=True)
    for lp in sorted((work / "layout").glob("*.json")):
        lay = json.loads(lp.read_text(encoding="utf-8"))
        tr = {}
        for sg in lay["segments"]:
            if sg.get("role") == "pageno" or sg.get("kind") == "skip":
                continue
            want, ws, n = factor * len(sg.get("text") or ""), [], 0
            while n < want:
                ws.append(rng.choice(WORDS))
                n += len(ws[-1]) + 1
            if ws:
                tr[sg["id"]] = " ".join(ws).capitalize()
        (work / "translations" / f"{lp.stem}.json").write_text(json.dumps(tr), encoding="utf-8")


def run(syn: Path, out: Path, books: list[str], pages: int, translation: bool, fresh: bool) -> dict:
    """Read, rebuild and score each book; one table for all of them."""
    import shutil
    import subprocess
    import sys
    out.mkdir(parents=True, exist_ok=True)
    res: dict = {}
    for b in books:
        work = out / b
        imgs = sorted((syn / b).glob("p*.jpg"))[:pages]
        if not imgs:
            print(f"{b}: no pages in {syn / b}")
            continue
        if fresh and work.exists():
            shutil.rmtree(work)
        if not (work / "layout").exists():
            subprocess.run([sys.executable, "-m", "sefer_ocr", "extract", "--adapt", "off", "--source", "Hebrew",
                            "--target", "English", "-o", str(work)] + [str(p) for p in imgs],
                           check=True, stdout=subprocess.DEVNULL)
        from preserved_translations.rebuild import rebuild
        rebuild(work, "original", progress=lambda *_: None)
        r = score(work, syn / b, json_out=out / f"{b}.json", quiet=True)
        if translation:
            fake_translation(work)
            tr = rebuild(work, "translation", progress=lambda *_: None)
            r["translation"] = body_pt(work / "clean" / "translation" / "book.pdf")
            if tr.get("docx"):
                dx = docx_eval(tr["docx"], [])
                r["translation"].update({"docx_sect_bidi": dx["sect_bidi"], "docx_page_fmt": dx["page_fmt"]})
            fit = work / "clean" / "translation" / "fit.json"
            if fit.exists():
                r["translation"]["fit"] = json.loads(fit.read_text(encoding="utf-8")).get("summary")
            # the flowing edition (written by itself too: the default writes it only when the pages are tight)
            r["translation"]["auto_flow"] = bool(tr.get("flow"))
            rebuild(work, "translation", flow=True, progress=lambda *_: None)
            r["translation"]["flow"] = flow_eval(work)
        res[b] = r
    if not res:
        return res
    names = list(res)
    print(f"{'metric':24s} " + " ".join(f"{n[:14]:>14s}" for n in names))
    for k in KEYS:
        print(f"{k:24s} " + " ".join(f"{res[n]['mean'][k]:14.3f}" for n in names))
    for k in ("para_order_lis", "docx_word_f1", "sect_bidi", "page_start", "page_fmt", "gt_first_pageno", "rashi_face",
              "distinct_sizes"):
        print(f"docx {k:19s} " + " ".join(f"{str(round(v, 3) if isinstance(v, float) else v):>14s}"
                                          for v in (res[n].get("docx", {}).get(k) for n in names)))
    for k in ("title", "lang", "r2l", "page_labels"):
        print(f"pdf {k:20s} " + " ".join(f"{str(res[n]['pdf'].get(k))[:14]:>14s}" for n in names))
    if translation:
        for k in ("dominant_pt", "under_8pt", "docx_sect_bidi", "docx_page_fmt", "tight_pages"):
            vs = [res[n]["translation"].get(k, (res[n]["translation"].get("fit") or {}).get(k)) for n in names]
            print(f"translation {k:12s} " + " ".join(f"{str(round(v, 3) if isinstance(v, float) else v):>14s}" for v in vs))
        for k in ("auto_flow", "flow_pages", "body_pt", "min_pt", "under_8pt", "text_cer", "paragraphs_found", "order_lis",
                  "spans_outside_block", "lines_set_smaller", "source_marks", "search_hit", "docx_word_f1",
                  "docx_headings"):
            vs = [(res[n]["translation"].get("flow") or {}).get(k, res[n]["translation"].get(k)) for n in names]
            print(f"flow {k:19s} " + " ".join(f"{str(round(v, 4) if isinstance(v, float) else v):>14s}" for v in vs))
    (out / "summary.json").write_text(json.dumps(
        {n: {"mean": r["mean"], "pdf": r["pdf"], "docx": r.get("docx"), "translation": r.get("translation")}
         for n, r in res.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


DEFAULT_BOOKS = "prose-mesilat-1,twocol-kitzur-2,talmud-berakhot,chumash-genesis-1"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="score one rebuilt work folder")
    s.add_argument("--work", required=True, type=Path)
    s.add_argument("--gt", required=True, type=Path)
    s.add_argument("--text", default="original")
    s.add_argument("--json", type=Path)
    s = sub.add_parser("run", help="read, rebuild and score books of a synthetic corpus")
    s.add_argument("--syn", required=True, type=Path, help="output folder of layout_corpus/synth.py")
    s.add_argument("--out", required=True, type=Path, help="work folders and results (outside the repository)")
    s.add_argument("--books", default=DEFAULT_BOOKS, help="comma-separated book folders, or 'all'")
    s.add_argument("--pages", type=int, default=3, help="pages per book")
    s.add_argument("--translation", action="store_true",
                   help="also rebuild with a made-up English translation 1.8x as long, and report its type size")
    s.add_argument("--fresh", action="store_true", help="read the pages again even if OUT has their layout")
    a = ap.parse_args()
    if a.cmd == "score":
        score(a.work, a.gt, a.text, a.json)
    else:
        books = sorted(p.name for p in a.syn.iterdir() if p.is_dir()) if a.books == "all" else a.books.split(",")
        run(a.syn, a.out, books, a.pages, a.translation, a.fresh)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    main()
