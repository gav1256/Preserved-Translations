"""The rebuild score's own helpers (tools/eval_rebuild.py)."""
import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("pymupdf")
pytest.importorskip("cv2")

_spec = importlib.util.spec_from_file_location(
    "eval_rebuild", Path(__file__).resolve().parent.parent / "tools" / "eval_rebuild.py")
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)


def test_helpers():
    assert E.lev("abc", "abd") == 1 and E.lev("", "ab") == 2
    assert E.lis([3, 1, 2, 5, 4]) == 3
    assert E.norm("a  b‏") == "a b"
    gt = [{"bbox": [0, 0, 100, 20]}, {"bbox": [0, 40, 100, 60]}]
    got = [{"bbox": [2, 41, 98, 60]}, {"bbox": [0, 1, 100, 21]}]
    assert sorted((i, j) for i, j, _ in E.match(gt, got)) == [(0, 1), (1, 0)]
    assert E.font_class("NotoRashiHebrew-Bold") == ("rashi", True)


def test_fake_translation(tmp_path):
    (tmp_path / "layout").mkdir()
    lay = {"segments": [{"id": "s1", "text": "x" * 100, "role": ""}, {"id": "s2", "text": "17", "role": "pageno"}]}
    (tmp_path / "layout" / "p001.json").write_text(json.dumps(lay), encoding="utf-8")
    E.fake_translation(tmp_path)
    tr = json.loads((tmp_path / "translations" / "p001.json").read_text(encoding="utf-8"))
    assert set(tr) == {"s1"} and 170 <= len(tr["s1"]) <= 200
