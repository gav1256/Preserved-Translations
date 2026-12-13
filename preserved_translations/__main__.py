# FriBiDi must be loaded before anything imports Pillow's font module: Pillow looks for it
# only once, when PIL._imagingft loads, and the CLI imports it (native.py)
from .native import load_fribidi

load_fribidi()

from .cli import main  # noqa: E402

main()
