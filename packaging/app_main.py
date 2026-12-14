"""PyInstaller entry for the app window (and `mcp` on macOS)."""
import multiprocessing

# the OCR engine can read pages in worker processes; in a packed program each
# worker starts this file again, and this call makes it run the worker instead
multiprocessing.freeze_support()

from preserved_translations.desktop.__main__ import main  # noqa: E402

main()
