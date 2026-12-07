import base64
import io
from pathlib import Path

from PIL import Image


def page_jpeg_b64(path: Path, max_side: int = 2400) -> str:
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode()


def scale_for(path: Path, max_side: int = 2400) -> float:
    w, h = Image.open(path).size
    return min(1.0, max_side / max(w, h))
