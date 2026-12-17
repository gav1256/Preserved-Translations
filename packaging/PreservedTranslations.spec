# PyInstaller spec: `pyinstaller packaging/PreservedTranslations.spec`
# Builds "Preserved Translations.app" (macOS) or a folder with
# "Preserved Translations.exe" + pt-mcp.exe (Windows), or a folder with
# "Preserved Translations" (Linux; `mcp` and `set-key` are arguments of it).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
pkg = ROOT / "preserved_translations"
ICON = str(ROOT / "packaging" / "daflingo.ico") if sys.platform == "win32" else None  # DafLingo
datas = [(str(p), "preserved_translations/fonts") for p in (pkg / "fonts").glob("*.ttf")]
datas += [(str(pkg / "fonts" / "OFL.txt"), "preserved_translations/fonts")]
datas += [(str(p), str(Path("preserved_translations") / p.parent.relative_to(pkg))) for p in (pkg / "web").rglob("*") if p.is_file()]
binaries = [(str(p), ".") for p in (ROOT / "packaging" / "native").glob("*") if p.is_file()]
hidden = (collect_submodules("preserved_translations") + collect_submodules("sefer_ocr") + collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli"))
          + collect_submodules("uvicorn") + ["keyring.backends", "anthropic", "openai", "docx", "certifi"])
datas += collect_data_files("mcp")
datas += collect_data_files("docx")   # python-docx's blank document and styles
datas += collect_data_files("certifi")   # CA certificates, for Linux systems where the bundled OpenSSL finds none (native.py)

def analysis(script):
    return Analysis([str(ROOT / "packaging" / script)], pathex=[str(ROOT)], binaries=binaries, datas=datas,
                    hiddenimports=hidden, excludes=["tkinter", "matplotlib"], noarchive=False)

a = analysis("app_main.py")
pyz = PYZ(a.pure)
app_exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Preserved Translations",
              console=False, icon=ICON, argv_emulation=False)
parts = [app_exe, a.binaries, a.datas]
if sys.platform == "win32":
    m = analysis("mcp_main.py")
    mcp_exe = EXE(PYZ(m.pure), m.scripts, [], exclude_binaries=True, name="pt-mcp", console=True,
                  icon=ICON)
    parts += [mcp_exe, m.binaries, m.datas]
coll = COLLECT(*parts, name="Preserved Translations")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Preserved Translations.app", bundle_identifier="io.github.gav1256.preservedtranslations",
                 info_plist={"CFBundleDocumentTypes": [{"CFBundleTypeName": "Book package",
                                                        "CFBundleTypeRole": "Viewer",
                                                        "LSItemContentTypes": ["public.zip-archive",
                                                                               "com.adobe.pdf"]}],
                             "NSHighResolutionCapable": True})
