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


# --- one-click update ---------------------------------------------------------------
# "Update now" downloads this computer's file from the release, checks it against
# the SHA-256 that GitHub lists for it, unpacks it beside the installed copy, and
# hands over to a small helper script: the helper waits for the app to close,
# swaps the old program folder for the new one (keeping the old one until the new
# one is in place, and putting it back if the swap fails), and starts Daflingo
# again. Books, settings and keys live elsewhere (settings.config_dir, the
# keyring) and are not touched. Windows and Linux; a Mac copy is not signed by
# Apple, so it keeps the Download button.

RELEASE = "https://api.github.com/repos/gav1256/Preserved-Translations/releases/tags/v{v}"
APP_NAME = "Preserved Translations"     # the program file inside the app folder
STAGE = ".daflingo-update"              # beside the app folder: same disk, so the swap is a rename
FAILED = "app-update-failed.txt"        # the helper's note when the swap did not work


class UpdateError(Exception):
    """The update could not be got or checked; the copy in use is unchanged."""


def asset_name() -> str:
    return f"Daflingo-{platform_key()}" + (".tar.gz" if sys.platform.startswith("linux") else ".zip")


def app_dir() -> Path | None:
    """The folder of the running packaged app (the one to replace), or None
    when this is not the packaged app (run from source)."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def can_update_here() -> bool:
    """Windows and Linux copies of the packaged app whose folder we may write
    beside; anything else keeps the Download button."""
    d = app_dir()
    if d is None or not (sys.platform == "win32" or sys.platform.startswith("linux")):
        return False
    import os
    return os.access(d.parent, os.W_OK) and os.access(d, os.W_OK)


def release_asset(version: str, timeout: float = 20) -> dict:
    """{"url", "size", "sha256"} of this computer's file in release v<version>."""
    req = urllib.request.Request(RELEASE.format(v=version), headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"Daflingo/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise UpdateError(f"Could not reach the Daflingo releases ({e}). Try again later, or press Download.")
    name = asset_name()
    for a in rel.get("assets") or []:
        if a.get("name") == name:
            digest = str(a.get("digest") or "")
            if not digest.startswith("sha256:"):
                raise UpdateError(f"Release {version} lists no checksum for {name}; use Download instead.")
            return {"url": a["browser_download_url"], "size": int(a.get("size") or 0),
                    "sha256": digest.split(":", 1)[1].lower()}
    raise UpdateError(f"Release {version} has no {name} yet. Try again in a few minutes.")


def download(asset: dict, dest: Path, progress=None, timeout: float = 60) -> Path:
    """Fetches the file to dest and checks its size and SHA-256; a file that
    does not match is deleted and refused. progress(done_mb, total_mb)."""
    import hashlib
    h = hashlib.sha256()
    got = 0
    total_mb = max(1, round(asset["size"] / 1e6)) if asset.get("size") else 0
    req = urllib.request.Request(asset["url"], headers={"User-Agent": f"Daflingo/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
            last = -1
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                mb = int(got / 1e6)
                if progress and mb != last:
                    last = mb
                    progress(min(mb, total_mb), total_mb)
    except Exception as e:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        if type(e).__name__ == "Stopped":
            raise
        raise UpdateError(f"The download stopped ({e}). Nothing was changed; try again.")
    if (asset.get("size") and got != asset["size"]) or h.hexdigest() != asset["sha256"]:
        dest.unlink(missing_ok=True)
        raise UpdateError("The downloaded file does not match the release's checksum, so it was not used. "
                          "Nothing was changed; try again.")
    return dest


def _exe(folder: Path) -> Path:
    return folder / (APP_NAME + ".exe" if sys.platform == "win32" else APP_NAME)


def unpack(archive: Path, into: Path) -> Path:
    """Unpacks the download (refusing any entry that would land outside
    `into`) and returns its program folder (Daflingo/app)."""
    import shutil
    import tarfile
    import zipfile
    if into.exists():
        shutil.rmtree(into)
    into.mkdir(parents=True)
    root = into.resolve()

    def inside(name: str) -> bool:
        p = (root / name).resolve()
        return p == root or root in p.parents
    if archive.name.endswith(".tar.gz"):
        with tarfile.open(archive, "r:gz") as t:
            for m in t.getmembers():
                if not inside(m.name) or m.isdev() or ((m.issym() or m.islnk()) and not inside(
                        str(Path(m.name).parent / m.linkname) if m.issym() else m.linkname)):
                    raise UpdateError(f"The download holds an unexpected entry ({m.name}); it was not used.")
            try:
                t.extractall(root, filter="data")
            except TypeError:   # a Python without extraction filters (checked above anyway)
                t.extractall(root)
    else:
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if not inside(n):
                    raise UpdateError(f"The download holds an unexpected entry ({n}); it was not used.")
            z.extractall(root)
    app = root / "Daflingo" / "app"
    if not _exe(app).is_file():
        raise UpdateError("The download has no Daflingo program in it; it was not used.")
    return app


def prepare(version: str, progress=None) -> dict:
    """Everything before the swap, in the background: the file, its checksum,
    unpacking it beside the app. Returns what start_swap needs."""
    d = app_dir()
    if d is None:
        raise UpdateError("Only the installed app can update itself; this copy runs from source.")
    stage = d.parent / STAGE
    stage.mkdir(exist_ok=True)
    asset = release_asset(version)
    print(f"Downloading Daflingo {version} ({asset['size'] / 1e6:.0f} MB)…")
    archive = download(asset, stage / asset_name(), progress=progress)
    print("Checksum matches. Unpacking…")
    new = unpack(archive, stage / "new")
    archive.unlink(missing_ok=True)
    return {"version": version, "new": str(new), "app": str(d), "stage": str(stage)}


WIN_HELPER = r"""param([int]$AppPid, [string]$New, [string]$Dest, [string]$Exe, [string]$Note)
$ErrorActionPreference = 'Stop'
try { Wait-Process -Id $AppPid -Timeout 120 -ErrorAction SilentlyContinue } catch {}
$old = "$Dest.old"
if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue }
$moved = $false
for ($i = 0; $i -lt 30 -and -not $moved; $i++) {
    try { Move-Item -LiteralPath $Dest -Destination $old; $moved = $true }
    catch {
        if ($i -eq 10) {   # still in use: the MCP program of this copy (pt-mcp.exe) may be running
            Get-Process 'pt-mcp', 'Preserved Translations' -ErrorAction SilentlyContinue |
                Where-Object { $_.Path -and $_.Path.StartsWith($Dest) } | Stop-Process -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Seconds 1
    }
}
if ($moved) {
    try { Move-Item -LiteralPath $New -Destination $Dest }
    catch { Move-Item -LiteralPath $old -Destination $Dest; $moved = $false }
}
if ($moved) {
    Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue
} else {
    Set-Content -LiteralPath $Note -Value "Daflingo could not replace its program folder ($Dest): a file in it was in use. Close Daflingo and Claude, then press Update now again, or use Download."
}
Start-Process -FilePath $Exe -WorkingDirectory $Dest
"""

SH_HELPER = r"""#!/bin/sh
# Daflingo update: wait for the app to close, swap the program folder, start it again
pid=$1; new=$2; dest=$3; exe=$4; note=$5
i=0
while kill -0 "$pid" 2>/dev/null && [ $i -lt 240 ]; do sleep 0.5; i=$((i+1)); done
rm -rf "$dest.old"
if mv "$dest" "$dest.old"; then
    if mv "$new" "$dest"; then rm -rf "$dest.old"
    else mv "$dest.old" "$dest"; echo "Daflingo could not put the new version in place ($dest). Use Download instead." > "$note"; fi
else
    echo "Daflingo could not replace its program folder ($dest). Use Download instead." > "$note"
fi
exec "$exe" >/dev/null 2>&1
"""


def _clean_env() -> dict:
    """The environment for the new copy: without the running app's own
    PyInstaller settings, so it starts as a program of its own."""
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI_", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def start_swap(prep: dict, note_dir: Path) -> None:
    """Starts the helper that swaps the folders once this app has closed. The
    caller closes the app right after."""
    import os
    import subprocess
    stage, app, new = Path(prep["stage"]), Path(prep["app"]), Path(prep["new"])
    note = note_dir / FAILED
    note.unlink(missing_ok=True)
    exe = _exe(app)
    if sys.platform == "win32":
        helper = stage / "update.ps1"
        helper.write_text(WIN_HELPER, encoding="utf-8-sig")
        flags = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED_PROCESS, NEW_PROCESS_GROUP, NO_WINDOW
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                          "-File", str(helper), "-AppPid", str(os.getpid()), "-New", str(new), "-Dest", str(app),
                          "-Exe", str(exe), "-Note", str(note)],
                         creationflags=flags, close_fds=True, env=_clean_env(), cwd=str(stage))
    else:
        helper = stage / "update.sh"
        helper.write_text(SH_HELPER, encoding="utf-8")
        subprocess.Popen(["/bin/sh", str(helper), str(os.getpid()), str(new), str(app), str(exe), str(note)],
                         start_new_session=True, close_fds=True, env=_clean_env(), cwd=str(stage),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def after_start(note_dir: Path) -> str:
    """On start: removes what an update left beside the app, and returns the
    helper's note if the last swap did not work ("" otherwise)."""
    import shutil
    d = app_dir()
    if d is not None:
        for leftover in (d.parent / STAGE, d.with_name(d.name + ".old")):
            if leftover.exists():
                shutil.rmtree(leftover, ignore_errors=True)
    f = note_dir / FAILED
    try:
        text = f.read_text(encoding="utf-8-sig").strip()
        f.unlink()
        return text
    except OSError:
        return ""
