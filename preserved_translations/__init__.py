"""Translate scanned books while preserving layout, images and handwriting."""
__version__ = "0.2.1"

from .native import fix_frozen_env as _fix_frozen_env

_fix_frozen_env()   # the packaged app: child programs' libraries, SSL certificates (native.py)
