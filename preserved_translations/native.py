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
import os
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


# --- the packaged app on Linux (PyInstaller) ---------------------------------
CA_BUNDLES = ["/etc/ssl/certs/ca-certificates.crt",                # Debian, Ubuntu, Arch, Manjaro, Gentoo
              "/etc/pki/tls/certs/ca-bundle.crt",                  # Fedora, RHEL
              "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
              "/etc/ssl/ca-bundle.pem",                            # openSUSE
              "/etc/ssl/cert.pem"]                                 # Alpine, macOS


def fix_frozen_env() -> None:
    """Undo what the packaged program's own setup would do to other programs,
    and point its SSL at certificates that exist. Run once, at start-up.

    1. PyInstaller starts the app with LD_LIBRARY_PATH pointing at its own
       folder, which holds an older libstdc++ than newer distributions use.
       Programs the app starts (tesseract, the file manager) inherit it and
       fail to start ("GLIBCXX_3.4.32 not found"). The app itself has already
       loaded its libraries, so the variable goes back to what it was before
       the app started (PyInstaller keeps that in LD_LIBRARY_PATH_ORIG). A
       copy of the app started again (a worker process) goes through
       PyInstaller's start-up and gets its folder back.
    2. The OpenSSL bundled with the app looks for certificates where the
       build machine (Ubuntu) keeps them, /usr/lib/ssl; Arch, Fedora and
       others keep them elsewhere, so every HTTPS call failed with
       CERTIFICATE_VERIFY_FAILED. SSL_CERT_FILE is set to the system's own
       bundle, or to certifi's bundled copy when none is found. A value the
       person set is kept."""
    if not getattr(sys, "frozen", False) or sys.platform == "win32":
        return
    if sys.platform.startswith("linux"):
        orig = os.environ.get("LD_LIBRARY_PATH_ORIG")
        if orig:
            os.environ["LD_LIBRARY_PATH"] = orig
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)
    cur = os.environ.get("SSL_CERT_FILE")
    if cur and os.path.isfile(cur):
        return
    import ssl
    paths = ssl.get_default_verify_paths()
    if paths.cafile and os.path.isfile(paths.cafile):
        return                                   # OpenSSL finds the system's certificates itself
    if paths.capath and os.path.isdir(paths.capath) and any(n.endswith(".0") for n in os.listdir(paths.capath)):
        return
    found = next((c for c in CA_BUNDLES if os.path.isfile(c)), None)
    if not found:
        try:
            import certifi
            found = certifi.where()
        except ImportError:
            return
    os.environ["SSL_CERT_FILE"] = found
