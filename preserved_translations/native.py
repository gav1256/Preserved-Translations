"""Makes right-to-left text work on Mac, Windows and Linux.

Pillow lays out Hebrew with libraqm, which it bundles, but raqm needs the
FriBiDi library, which Pillow's Mac and Windows wheels do not include, and
which Pillow opens by bare file name when its font module first loads
(Pillow 10-13: "libfribidi.dylib" on macOS, "fribidi" / "fribidi-0" /
"libfribidi-0" on Windows). The packaged app ships FriBiDi next to its other
files. On Windows, loading it first is enough (a DLL already loaded is found
by name). On macOS, dlopen of a bare name looks in the current folder, so
Pillow's font module is imported while a folder holding a file named exactly
libfribidi.dylib is current; Homebrew's libfribidi.0.dylib under its own name
is not found that way. On Linux, Pillow's wheels open the system's
"libfribidi.so.0", which most desktops have but a minimal install may not; the
packaged app ships its own, and loading it first with RTLD_GLOBAL is enough
(dlopen matches a library already loaded by its soname). Run before Pillow's
ImageFont is first used."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

NAMES = {"darwin": ["libfribidi.dylib"],  # the name Pillow dlopens
         "win32": ["fribidi.dll", "fribidi-0.dll", "libfribidi-0.dll"],
         "linux": ["libfribidi.so.0"]}
DIRS = {"darwin": ["/opt/homebrew/lib", "/usr/local/lib", "/opt/local/lib"],
        "win32": [r"C:\msys64\ucrt64\bin", r"C:\msys64\mingw64\bin"],
        "linux": []}  # the system's own copy is found by name (below)


def load_fribidi() -> bool:
    if sys.platform not in NAMES:
        return True
    here = [Path(getattr(sys, "_MEIPASS", "")), Path(sys.executable).parent, Path(__file__).parent / "lib"]
    for d in [*here, *map(Path, DIRS[sys.platform])]:
        for n in NAMES[sys.platform]:
            p = d / n
            if p.is_file():
                try:
                    mode = getattr(ctypes, "RTLD_GLOBAL", 0)
                    ctypes.CDLL(str(p), mode=mode)
                except OSError:
                    continue
                if sys.platform == "darwin":
                    # Pillow tries FriBiDi once, when its font module loads
                    if "PIL._imagingft" not in sys.modules:
                        import os
                        cwd = os.getcwd()
                        try:
                            os.chdir(p.parent)
                            import PIL._imagingft  # noqa: F401  (finds libfribidi.dylib here)
                        finally:
                            os.chdir(cwd)
                    return _raqm_ok()
                return True
    if sys.platform == "linux":  # not bundled (run from source): the system's library, if any
        try:
            ctypes.CDLL("libfribidi.so.0", mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            return False
    return False


def _raqm_ok() -> bool:
    from PIL import features
    return bool(features.check("raqm"))
