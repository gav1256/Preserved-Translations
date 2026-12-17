"""App settings: chosen back-end, model and server address per back-end, and
API keys. Keys go to the system keychain (macOS Keychain, Windows Credential
Manager) through `keyring`; they are never written to a settings file."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ..providers.llm import BACKENDS

SERVICE = "Preserved Translations"


def config_dir() -> Path:
    try:
        from platformdirs import user_config_dir
        d = Path(user_config_dir("Preserved Translations", appauthor=False))
    except ImportError:
        d = Path.home() / ".preserved-translations"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "settings.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")

    # back-end ----------------------------------------------------------
    @property
    def backend(self) -> str:
        b = self.data.get("backend", "anthropic")
        return b if b in BACKENDS or b in ("manual", "mcp") else "anthropic"

    @backend.setter
    def backend(self, v: str):
        self.data["backend"] = v

    def get(self, backend: str, key: str, default: str = "") -> str:
        return self.data.get("backends", {}).get(backend, {}).get(key, default)

    def set(self, backend: str, key: str, value: str):
        self.data.setdefault("backends", {}).setdefault(backend, {})[key] = value

    def model_choice(self, backend: str) -> str:
        """What the person picked: a model id, or "auto" (the default for API services)."""
        m = self.get(backend, "model")
        if m:
            return m
        b = BACKENDS.get(backend)
        return "auto" if b and not b.local else (b.default_model if b else "")

    def model(self, backend: str) -> str:
        """The model id to use ("Auto" resolved to the service's current top model)."""
        from ..providers import models
        b = BACKENDS.get(backend)
        if not b:
            return ""
        choice = self.model_choice(backend)
        return models.resolve(backend, choice, b.default_model) if not b.local else choice

    def base_url(self, backend: str) -> str:
        return self.get(backend, "base_url") or (BACKENDS[backend].base_url or "" if backend in BACKENDS else "")

    @property
    def library(self) -> str:
        return self.data.get("library", "")

    @property
    def vflat_dir(self) -> str:
        """The folder vFlat Desktop ("Send to PC") saves into; empty: found from vFlat's own settings."""
        return self.data.get("vflat_dir", "")

    @vflat_dir.setter
    def vflat_dir(self, v: str):
        self.data["vflat_dir"] = v

    # translation requests ------------------------------------------------
    @property
    def chunk_chars(self) -> int:
        """Source characters per request; 0 = the translation type's size."""
        try:
            return max(0, int(self.data.get("chunk_chars") or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def edit_pass(self) -> bool:
        """A second request per chunk edits the draft against the source."""
        return bool(self.data.get("edit_pass"))

    @property
    def audit_pass(self) -> bool:
        """A checking request per chunk proposes minimal corrections."""
        return bool(self.data.get("audit_pass"))

    @property
    def translation_instructions(self) -> str:
        """The person's own instructions on the translation's style and
        language, sent with every request of every book (a book can add its
        own, or leave these out)."""
        v = self.data.get("translation_instructions")
        return v if isinstance(v, str) else ""

    # Google Vision for English lines (sefer_ocr.google_ocr) -------------
    GOOGLE = "google_vision"

    @property
    def english_ocr(self) -> str:
        return "google" if self.data.get("english_ocr") == "google" else "tesseract"

    def apply_ocr_env(self) -> str:
        """Puts the Google Vision key (keychain or environment) where sefer_ocr
        looks for it; the English reader to use ('tesseract' without a key)."""
        if self.english_ocr != "google":
            return "tesseract"
        k = self.api_key(self.GOOGLE)
        if k:
            os.environ["GOOGLE_VISION_API_KEY"] = k
        from sefer_ocr import google_ocr
        return "google" if google_ocr.api_key() else "tesseract"

    # pages read at the same time ------------------------------------------
    MAX_PAGE_WORKERS = 8

    @property
    def page_workers(self) -> int:
        """Pages the OCR reads at once, each in a process of its own: 1 by
        default (one after another, so the computer stays free for other
        programs); more reads a book faster and uses that many processor
        cores. The result is the same."""
        try:
            return max(1, min(self.MAX_PAGE_WORKERS, int(self.data.get("page_workers") or 1)))
        except (TypeError, ValueError):
            return 1

    # readers tried on unclear spots before the person is asked ------------
    @property
    def spot_chain(self) -> list[str]:
        """The readers tried on an unclear spot, in order: 'dicta', 'google',
        'engine' and (when turned on) 'ai'. Default: Dicta, Google, our OCR.
        'heocr' (the second line reader, on this computer) is always tried
        first, on spots and on single words; it also reads the quote marks
        of the whole book (spots.quote_marks)."""
        first = self.data.get("spot_first", "dicta")
        off = set(self.data.get("spot_off") or [])
        order = ["dicta", "heocr", "google", "engine", "ai"]
        if first in order:
            order.remove(first)
            order.insert(0, first)
        return [r for r in order if r not in off]

    def apply_spot_env(self) -> None:
        """Google Vision reads spots with the key set on the OCR tab."""
        k = self.api_key(self.GOOGLE)
        if k:
            os.environ["GOOGLE_VISION_API_KEY"] = k

    # AI reading of unclear spots (opt-in, off by default) -----------------
    @property
    def spot_reader(self) -> str:
        """'' (off) or the back-end that reads unclear spots from their crops."""
        b = self.data.get("spot_reader", "")
        return b if b in BACKENDS else ""

    @property
    def ai_proofread(self) -> bool:
        """Off by default: the AI reader above proofreads the OCR text of a
        very poor scan (text only; proofread.py)."""
        return bool(self.data.get("ai_proofread")) and bool(self.spot_reader)

    @property
    def ai_guesses(self) -> bool:
        """Off by default: where no reader can settle a spot or word, the AI
        reader puts in its best guess, in {curly braces} (guesses.py)."""
        return bool(self.data.get("ai_guesses"))

    def spot_kwargs(self) -> dict:
        b = self.spot_reader
        if not b:
            return {}
        return {"model": self.data.get("spot_model") or self.model(b) or BACKENDS[b].default_model,
                "api_key": self.api_key(b) or None, "base_url": self.base_url(b) or None,
                "guess": self.ai_guesses}

    # AI reading of decorated first letters (drop caps) -------------------
    @property
    def initial_reader(self) -> str:
        """The back-end that names decorated first letters from their crops:
        the person's choice; by default the spot reader, else Claude when a
        Claude key is set ('' = off)."""
        if "initial_reader" in self.data:
            b = self.data["initial_reader"]
            return b if b in BACKENDS else ""
        if self.spot_reader:
            return self.spot_reader
        return "anthropic" if self.api_key("anthropic") else ""

    def initial_kwargs(self) -> dict:
        b = self.initial_reader
        if not b:
            return {}
        model = self.data.get("spot_model") if b == self.spot_reader else ""
        return {"model": model or self.model(b) or BACKENDS[b].default_model,
                "api_key": self.api_key(b) or None, "base_url": self.base_url(b) or None}

    @property
    def tesseract(self) -> str:
        return self.data.get("tesseract", "")

    # keys ----------------------------------------------------------------
    @staticmethod
    def api_key(backend: str) -> str:
        try:
            import keyring
            k = keyring.get_password(SERVICE, backend)
            if k:
                return k
        except Exception:  # no keychain available
            pass
        env = BACKENDS[backend].key_env if backend in BACKENDS else (
            "GOOGLE_VISION_API_KEY" if backend == Settings.GOOGLE else None)
        return os.environ.get(env, "") if env else ""

    @staticmethod
    def set_api_key(backend: str, key: str) -> bool:
        """True when stored in the keychain."""
        try:
            import keyring
            if key:
                keyring.set_password(SERVICE, backend, key)
            else:
                try:
                    keyring.delete_password(SERVICE, backend)
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def provider_kwargs(self, backend: str) -> dict:
        """Keyword arguments for providers.get_provider(backend, ...)."""
        if backend in ("anthropic", "openai"):
            # the key goes to the client itself, never into os.environ, where
            # every program this one starts (Tesseract, helpers) would get it
            kw = {}
            k = self.api_key(backend)
            if k:
                kw["api_key"] = k
            m = self.model(backend)
            if m:
                kw["model"] = m
            return kw
        if backend in BACKENDS:
            return {"model": self.model(backend), "api_key": self.api_key(backend) or None,
                    "base_url": self.base_url(backend) or None}
        return {}


def mcp_command() -> tuple[str, list[str]]:
    """How a chat app should start our MCP server."""
    if getattr(sys, "frozen", False):  # the packaged app
        console = Path(sys.executable).with_name("pt-mcp.exe")  # Windows: a console twin for stdio
        if sys.platform == "win32" and console.exists():
            return str(console), []
        return sys.executable, ["mcp"]
    return sys.executable, ["-m", "preserved_translations", "mcp"]


def package_dir() -> str:
    """Folder that holds the preserved_translations package (for PYTHONPATH)."""
    return str(Path(__file__).resolve().parents[2])


def claude_config_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def add_to_claude_desktop(library: str = "") -> Path:
    """Adds (or updates) our server in Claude Desktop's config, keeping the rest."""
    p = claude_config_path()
    data = {}
    if p.exists():
        text = p.read_text(encoding="utf-8").strip()
        data = json.loads(text) if text else {}
        p.with_suffix(".json.bak").write_text(text, encoding="utf-8")
    cmd, args = mcp_command()
    entry = {"command": cmd, "args": args}
    env = {}
    if library:
        env["PRESERVED_TRANSLATIONS_LIBRARY"] = library
    if not getattr(sys, "frozen", False):
        env["PYTHONPATH"] = package_dir()
    if env:
        entry["env"] = env
    data.setdefault("mcpServers", {})["preserved-translations"] = entry
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return p
