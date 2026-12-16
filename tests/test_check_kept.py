"""A check after a fix: each page's measures (sharpness, glare, cut edges...)
are kept by the page's picture and lines, and the pictures are opened ahead
of the check, so only the pages that changed are measured again and the
report is the same as a check that measured everything."""
import json

import numpy as np
import pytest
from PIL import Image

from preserved_translations import jobs
from preserved_translations.library import Library


def _book(tmp_path, n=3):
    lib = Library(tmp_path / "lib")
    root = lib.root / "b"
    (root / "work" / "layout").mkdir(parents=True)
    (root / "work" / "pages").mkdir()
    (root / "book.json").write_text(json.dumps({"title": "B", "language": "en"}), encoding="utf-8")
    rng = np.random.default_rng(1)
    for i in range(1, n + 1):
        key = f"p{i:03d}"
        lines = [{"text": f"some words of line {k} here", "conf": 90, "height": 20, "body": 10,
                  "bbox": [40, 60 + 30 * k, 360, 80 + 30 * k]} for k in range(8)]
        lay = {"image": f"{key}.png", "size": [400, 600], "direction": "ltr", "streams": [],
               "segments": [{"id": "s1", "role": "body", "bbox": [40, 60, 360, 300], "text": "x", "lines": lines}]}
        (root / "work" / "layout" / f"{key}.json").write_text(json.dumps(lay), encoding="utf-8")
        a = np.full((600, 400), 235, np.uint8)
        for k in range(8):
            a[62 + 30 * k:78 + 30 * k, 40:360] = rng.integers(0, 120, (16, 320))
        Image.fromarray(a).save(root / "work" / "pages" / f"{key}.png")
    return lib, lib.get("b")


@pytest.fixture
def measured(monkeypatch):
    from sefer_ocr import rescan
    calls = []
    real = rescan.page_stats

    def spy(gray, lines, *a, **kw):
        calls.append(len(lines))
        return real(gray, lines, *a, **kw)
    monkeypatch.setattr(rescan, "page_stats", spy)
    monkeypatch.setattr(rescan, "printed_number", lambda gray, box: [])
    return calls


def _same(a, b):
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def test_measures_kept_by_picture_and_lines(tmp_path, measured):
    from sefer_ocr import rescan
    lib, b = _book(tmp_path)
    first = jobs.check_pages(b, quiet=True)
    assert len(measured) == 3
    assert (b.work / "rescan" / jobs.STATS_KEPT).exists()
    again = jobs.check_pages(b, quiet=True)
    assert len(measured) == 3                                  # nothing measured again
    assert _same(first, again)
    # a new photo of p002, and a line of p003 read again: those two pages are measured, no other
    with Image.open(b.work / "pages" / "p002.png") as im:
        a = np.array(im)
    a[:, :200] = 255 - a[:, :200]
    Image.fromarray(a).save(b.work / "pages" / "p002.png")
    lp = b.work / "layout" / "p003.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["segments"][0]["lines"][0]["text"] = "other words on the line"
    lp.write_text(json.dumps(lay), encoding="utf-8")
    jobs.check_pages(b, quiet=True)
    assert len(measured) == 5
    # the engine's own functions are back after the check
    assert rescan.page_stats.__name__ == "spy"
    assert rescan.Image is Image
    # only the pages of the last check are kept
    kept = json.loads((b.work / "rescan" / jobs.STATS_KEPT).read_text(encoding="utf-8"))
    assert len(kept["pages"]) == 3


def test_a_measure_of_older_code_is_taken_again(tmp_path, measured, monkeypatch):
    lib, b = _book(tmp_path, 2)
    jobs.check_pages(b, quiet=True)
    monkeypatch.setattr(jobs, "_stats_reader_tag", lambda: "newer")
    jobs.check_pages(b, quiet=True)
    assert len(measured) == 4


def test_engine_functions_restored_when_the_check_fails(tmp_path, measured, monkeypatch):
    from sefer_ocr import rescan
    lib, b = _book(tmp_path, 2)

    def broken(work, **kw):
        assert rescan.Image is not Image                       # pictures are opened ahead during the check
        with rescan.Image.open(work / "pages" / "p001.png") as im:
            assert im.mode == "L" and im.size == (400, 600)
        raise RuntimeError("engine failed")
    monkeypatch.setattr(rescan, "check", broken)
    with pytest.raises(RuntimeError):
        jobs.check_pages(b, quiet=True)
    assert rescan.Image is Image and rescan.page_stats.__name__ == "spy"
