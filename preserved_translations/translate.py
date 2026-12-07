"""Step 2: fill work/translations/<page>.json for every page that lacks one."""
from __future__ import annotations

import json
from pathlib import Path

from .providers import get_provider


def translate(work: Path, provider: str = "anthropic", **kw) -> list[str]:
    p = get_provider(provider, **kw)
    out_dir = work / "translations"
    out_dir.mkdir(parents=True, exist_ok=True)
    missing = []
    for lp in sorted((work / "layout").glob("*.json")):
        tp = out_dir / lp.name
        if tp.exists():
            continue
        layout = json.loads(lp.read_text())
        tr = p.translate(work / "pages" / layout["image"], layout)
        if tr is None:
            missing.append(lp.stem)
            continue
        tp.write_text(json.dumps(tr, ensure_ascii=False, indent=1))
        print("translated", lp.stem, flush=True)
    return missing
