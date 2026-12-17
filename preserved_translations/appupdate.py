"""Is a newer Daflingo out? The app asks GitHub for the latest release, at
most once a day, in the background, and shows a small line with a Download
button when it is newer than this copy. "Not now" hides that version; the
next one is shown again. Nothing is downloaded or installed by itself, and
nothing but the release question is sent.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from . import __version__

LATEST = "https://api.github.com/repos/gav1256/Preserved-Translations/releases/latest"
SITE = "https://daflingo.com"
DAY = 24 * 3600


def parse(v: str) -> tuple[int, ...]:
    """'v0.2.10' -> (0, 2, 10); anything after the numbers is left out."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(latest: str, current: str = __version__) -> bool:
    a, b = parse(latest), parse(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def platform_key() -> str:
    """The site's download name for this computer (daflingo.com/download/<key>)."""
    import platform
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        return "windows-arm64" if arm else "windows-x64"
    if sys.platform == "darwin":
        return "mac-arm64" if arm else "mac-intel"
    return "linux-arm64" if arm else "linux-x64"


def download_url() -> str:
    return f"{SITE}/download/{platform_key()}"


def _cache(folder: Path) -> Path:
    return folder / "app-update.json"


def latest(folder: Path, force: bool = False, timeout: float = 10) -> dict | None:
    """{"version", "url", "checked"} of the newest release, asked at most once
    a day (kept in folder/app-update.json); None when it can't be had."""
    f = _cache(folder)
    try:
        kept = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    if not force and kept.get("version") and time.time() - kept.get("checked", 0) < DAY:
        return kept
    try:
        req = urllib.request.Request(LATEST, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": f"Daflingo/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - offline, rate-limited: ask again next time
        return kept or None
    got = {**kept, "version": str(rel.get("tag_name", "")).lstrip("v"), "url": rel.get("html_url", ""),
           "checked": time.time()}
    try:
        f.write_text(json.dumps(got), encoding="utf-8")
    except OSError:
        pass
    return got


def to_offer(folder: Path, force: bool = False) -> str | None:
    """The newer version to tell the person about, or None (up to date,
    unknown, or they said "Not now" to that version)."""
    got = latest(folder, force=force)
    if not got or not newer(got.get("version", "")):
        return None
    if got.get("dismissed") == got["version"]:
        return None
    return got["version"]


def dismiss(folder: Path, version: str) -> None:
    f = _cache(folder)
    try:
        kept = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    kept["dismissed"] = version
    try:
        f.write_text(json.dumps(kept), encoding="utf-8")
    except OSError:
        pass
