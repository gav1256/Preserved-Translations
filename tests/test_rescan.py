"""Asking the person to send pages again: replace, add, move, remove pages;
unclear spots typed by the person or read by an AI model (opt-in)."""
import json

from PIL import Image

from preserved_translations import jobs
from preserved_translations.library import Library

from .conftest import make_page, needs_tesseract


def test_replace_add_move_remove_pages(tmp_path, package):
    b = Library(tmp_path / "lib").import_path(package)
    assert b.upload_names() == {"p001": "test-book_001.png", "p002": "test-book_002.png"}
    (b.work / "layout").mkdir()
    (b.work / "layout" / "p002.json").write_text("{}")
    new = tmp_path / "IMG_0099.jpg"
    make_page(new.with_suffix(".png"), 9)
    Image.open(new.with_suffix(".png")).convert("RGB").save(new)
    b.replace_page("p002", new)
    assert not (b.work / "layout" / "p002.json").exists()      # read again on the next run
    assert b.upload_names()["p002"] == "IMG_0099.jpg"
    # two missing pages go after p001, in order; then one before the first page
    new2, new3, new4 = (tmp_path / f"IMG_01{i}.png" for i in (10, 11, 12))
    for i, f in enumerate((new2, new3, new4), 10):
        make_page(f, i)
    assert b.add_pages("p001", [new2, new3]) == ["p001a", "p001b"]
    assert b.add_pages("p001", [new]) == []         # the photo already in the book as p002
    assert b.add_pages(None, [new4]) == ["p000a"]
    assert [p.name for p in b.inputs()] == ["p000a.png", "p001.png", "p001a.png", "p001b.png", "p002.png"]
    assert all(p.exists() for p in b.inputs())
    # a page out of place moves; a page sent twice goes
    moved = b.move_page("p000a", "p002")
    assert [p.stem for p in b.inputs()] == ["p001", "p001a", "p001b", "p002", moved]
    assert b.upload_names()[moved] == "IMG_0112.png"
    b.remove_page("p001b")
    assert [p.stem for p in b.inputs()] == ["p001", "p001a", "p002", moved]
    assert not (b.work / "pages" / "p001b.png").exists()


def test_skip_and_item_ids():
    e = {"action": "add", "after": {"key": "p012", "side": "right"}, "before": {"key": "p013", "side": "left"}}
    assert jobs.item_id(e) == "add:p012right,p013left"


@needs_tesseract
def test_read_book_writes_rescan_report(tmp_path, package):
    b = Library(tmp_path / "lib").import_path(package)
    jobs.extract_book(b, english_ocr="tesseract")
    rep = jobs.rescan_report(b)
    assert (b.work / "rescan.json").exists() and rep["images"] == 2
    assert all(e["action"] != "retake" for e in rep["rescan"]), rep["rescan"]


def _book_with_spot(tmp_path, package):
    b = Library(tmp_path / "lib").import_path(package)
    lay = {"image": "p001.png", "size": [1240, 1754], "direction": "ltr", "gutter": None,
           "streams": [{"id": "0:0", "page": 0}], "source": "p001.png", "segments": []}
    for i in range(1, 9):
        y = 100 + 70 * i
        conf, text = (92, "The priests entered from the east in the morning") if i < 8 else \
            (25, "Tbe pr1ests enlered frorn")
        lay["segments"].append({"id": f"s{i}", "kind": "text", "bbox": [150, y, 1000, y + 40], "text": text,
                                "stream": "0:0", "lines": [{"bbox": [150, y, 1000, y + 40], "text": text,
                                                            "conf": conf, "height": 40, "body": 18}]})
    # the page image to match: the text drawn in its boxes
    from PIL import ImageDraw
    from .conftest import _font
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    for sg in lay["segments"]:
        d.text((150, sg["bbox"][1]), sg["text"], font=_font(34), fill="black")
    im.save(b.work / "pages" / "p001.png")
    (b.work / "layout").mkdir()
    (b.work / "layout" / "p001.json").write_text(json.dumps(lay))
    (b.work / "translations").mkdir()
    (b.work / "translations" / "p001.json").write_text("{}")
    return b


def test_unclear_spot_typed(tmp_path, package):
    b = _book_with_spot(tmp_path, package)
    spots = [e for e in jobs.check_pages(b, quiet=True)["rescan"] if e["action"] == "unclear"]
    assert len(spots) == 1 and (b.work / spots[0]["crop"]).exists()
    jobs.fix_spot(b, spots[0], "The priests entered", "typed")
    seg = json.loads((b.work / "layout" / "p001.json").read_text())["segments"][-1]
    assert seg["text"] == "The priests entered" and seg["fixed_by"] == "typed"
    assert not (b.work / "translations" / "p001.json").exists()     # translated again
    assert not [e for e in jobs.rescan_report(b)["rescan"] if e["action"] == "unclear"]


def test_ai_reads_only_the_crop(tmp_path, package, monkeypatch):
    from preserved_translations.providers import llm
    sent = []

    def fake_init(self, backend="anthropic", model=None, **kw):
        self.model = model

    def fake_read(self, png, prompt):
        sent.append(png)
        return "The priests entered from the east"
    monkeypatch.setattr(llm.LLM, "__init__", fake_init)
    monkeypatch.setattr(llm.LLM, "read_image", fake_read)
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    r = jobs.read_spots_with_ai(b, "anthropic", model="claude-opus-5-5")
    assert r == {"read": 1, "left": 0}
    crop = Image.open(__import__("io").BytesIO(sent[0]))
    assert crop.height < 200     # one spot, never the page
    seg = json.loads((b.work / "layout" / "p001.json").read_text())["segments"][-1]
    assert seg["fixed_by"] == "ai" and seg["text"].startswith("The priests")


def test_ai_unreadable_stays_for_the_person(tmp_path, package, monkeypatch):
    from preserved_translations.providers import llm
    monkeypatch.setattr(llm.LLM, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(llm.LLM, "read_image", lambda self, png, prompt: "UNREADABLE")
    b = _book_with_spot(tmp_path, package)
    jobs.check_pages(b, quiet=True)
    assert jobs.read_spots_with_ai(b, "anthropic") == {"read": 0, "left": 1}


def test_ai_names_a_decorated_first_letter(tmp_path, package, monkeypatch):
    """A drop cap our OCR guessed (טוב for רוב): the AI gets only a crop of
    the letter and the start of its line, and its letter is joined again."""
    from preserved_translations.providers import llm
    sent = []
    monkeypatch.setattr(llm.LLM, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(llm.LLM, "read_image", lambda self, png, prompt: sent.append(png) or "ר")
    b = _book_with_spot(tmp_path, package)
    lp = b.work / "layout" / "p001.json"
    lay = json.loads(lp.read_text(encoding="utf-8"))
    lay["direction"] = "rtl"
    lay["segments"][0].update(text="טוב השיחות", lines=[{"bbox": [150, 170, 900, 210], "text": "טוב השיחות"}])
    lay["elements"] = [{"type": "initial", "bbox": [920, 165, 1000, 250], "holds": ["s1"], "text": "ט",
                        "guessed": True, "rest": "וב", "word": "טוב", "line": [150, 170, 900, 210]}]
    lp.write_text(json.dumps(lay), encoding="utf-8")
    assert jobs.read_initials_with_ai(b, "anthropic") == {"asked": 1, "changed": 1}
    crop = Image.open(__import__("io").BytesIO(sent[0]))
    assert crop.height < 150 and crop.width < 400      # the letter and a little of its line, never the page
    out = json.loads(lp.read_text(encoding="utf-8"))
    assert out["segments"][0]["text"] == "רוב השיחות" and out["elements"][0]["read_by"] == "ai"
    assert jobs.read_initials_with_ai(b, "anthropic") == {"asked": 0, "changed": 0}   # asked once only
