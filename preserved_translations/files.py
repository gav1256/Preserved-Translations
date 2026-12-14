"""Writing work files so that a crash, a kill or the laptop going to sleep
in mid-write cannot leave half a file: the text goes to a temporary file
beside the target, which then takes the target's place in one step."""
from __future__ import annotations

import json
import os
from pathlib import Path


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:  # some network drives cannot; the replace below still holds
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_json(path: Path, data, indent: int | None = 1) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def read_json(path: Path, default=None):
    """The file's JSON, or `default` when it is missing or cannot be read
    (cut short by a crash before files were written whole)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
