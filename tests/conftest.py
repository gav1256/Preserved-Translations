import json
import shutil
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import os

import pytest

os.environ.setdefault("DAFLINGO_NO_UPDATE_CHECK", "1")   # the app window asks GitHub for a newer version

# FriBiDi before Pillow's font module loads (Pillow looks for it only once; native.py)
from preserved_translations.native import load_fribidi

load_fribidi()

from PIL import Image, ImageDraw, ImageFont  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "detect_at_import: let a new book's language be found at import")


@pytest.fixture(autouse=True)
def _no_detection_at_import(monkeypatch, request):
    """A new book's language is found from sample pages at import (real OCR);
    tests set it themselves, except those marked detect_at_import."""
    if "detect_at_import" not in request.keywords:
        from preserved_translations import library
        monkeypatch.setattr(library, "_detect_language", lambda book: None)

TEXT = ["The Temple courtyard was surrounded by a wall.",
        "Its gates faced the four directions of the world,",
        "and every gate had chambers on both sides of it.",
        "The priests entered from the east in the morning."]


def _font(size):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"]:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def make_page(path: Path, n: int):
    """A synthetic English page (no book content in the repository)."""
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    f = _font(34)
    d.text((150, 120), f"Chapter {n}", font=_font(52), fill="black")
    y = 260
    for _ in range(3):
        for line in TEXT:
            d.text((150, y), line, font=f, fill="black")
            y += 52
        y += 40
    im.save(path)


@pytest.fixture
def package(tmp_path):
    """A Sefer Scanner book package (.zip) as the iPhone app writes it."""
    root = tmp_path / "pkg" / "test-book"
    (root / "pages").mkdir(parents=True)
    pages = []
    for i in (1, 2):
        name = f"test-book_{i:03d}.png"
        make_page(root / "pages" / name, i)
        pages.append({"page": i, "file": f"pages/{name}"})
    (root / "book.json").write_text(json.dumps({
        "format": "sefer-book", "format_version": 1, "title": "Test Book", "slug": "test-book",
        "language": "en", "reading_direction": "ltr", "page_count": 2, "dpi": 300,
        "pages_are_single": True, "made_by": "Sefer Scanner (iOS)", "pages": pages}))
    zp = tmp_path / "test-book.zip"
    with zipfile.ZipFile(zp, "w") as z:
        for p in root.rglob("*"):
            z.write(p, p.relative_to(root.parent).as_posix())
    return zp


class _Fake(BaseHTTPRequestHandler):
    requests: list = []

    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "fake-model", "object": "model", "owned_by": "me"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.requests.append(body)
        user = body["messages"][-1]["content"]
        assert isinstance(user, str), "the model must get text only, never an image"
        req = json.loads(user[user.index("{"):]) if "{" in user else {}  # the profile request is plain text
        if "paragraphs" in req:
            reply = {"translations": {pp["id"]: "עזרת המקדש הייתה מוקפת חומה." for pp in req["paragraphs"]
                                      if not pp.get("keep")}, "terms": []}
        else:  # the book profile request
            reply = {"title": "Test", "genre": "", "subject": "", "style": "", "notes": ""}
        self._send({"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)}}]})


@pytest.fixture
def fake_llm():
    """A local OpenAI-compatible server (stands in for Ollama / LM Studio)."""
    _Fake.requests = []
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", _Fake.requests
    srv.shutdown()


needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
