"""`set-key BACKEND` (used by the Windows installer) stores the key read from stdin."""
import io
import sys

from preserved_translations.desktop import __main__ as entry
from preserved_translations.desktop.settings import Settings


def test_set_key_saves_from_stdin(monkeypatch):
    got = {}
    monkeypatch.setattr(Settings, "set_api_key", staticmethod(lambda b, k: got.update({b: k}) or True))
    monkeypatch.setattr(sys, "stdin", io.StringIO("  sk-ant-test-123  \n"))
    assert entry.set_key("anthropic") == 0
    assert got == {"anthropic": "sk-ant-test-123"}


def test_set_key_unknown_backend(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("x\n"))
    assert entry.set_key("no-such-backend") == 2
